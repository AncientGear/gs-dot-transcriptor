"""One listening session per WebSocket: streaming transcription + translation.

Pipeline::

    PCM frames ─▶ rolling window + energy VAD ─▶ STT pass (executor, never two at once)
                                             └─▶ LocalAgreement ─┬─▶ "partial"  (unstable tail)
                                                                 └─▶ line closed ─▶ "provisional"
                                                                        │
                                   final worker: STT pass (whole line, beam 5)
                                                                        │
                                                                   "segment"  (same id, replaces it)
                                                                        └─▶ translator worker
                                                                              ├─▶ "translation_delta"
                                                                              └─▶ "translation"

Design notes
------------
* Two passes (S2): the live pass keeps the partial moving, but what the client
  finally keeps is a whole-line re-transcription of the line's own audio with
  beam search, the line's language and the previous line as ``initial_prompt``.
  Translation (S3) only ever sees that final text.
* Provisional lines (S7): a closed line is sent at once as ``provisional`` with
  its first-pass text, and the final pass runs in its own worker, so the live
  worker never waits for it. The ``segment`` with the same id replaces it; a
  client that ignores ``provisional`` still gets every line from ``segment``.
  Final passes run one at a time and in line order (``_heard_until`` and the
  prompt context depend on the previous line).
* Anti-hallucination (S4): no live pass on less than ``min_pass_audio_s`` of new
  speech; passes whisper marks as no-speech / very low confidence / highly
  repetitive are ignored, and garbage lines are dropped before anything is
  committed or translated.
* A pass is never queued twice: new audio while a pass runs just makes the next
  pass take a larger window, so a slow model cannot build a backlog. Live and
  final passes share one model; a local model serialises them on its own lock.
* Transcription runs in the default executor, so the event loop keeps receiving
  audio (and delivering translations) while the model works.
* Committed lines go to a single translator worker. Lines committed while a
  translation is running are coalesced into ONE follow-up request whose
  ``translation``/``translation_delta`` messages carry every line id (``ids``),
  so latency stays bounded instead of queueing.
* Interview assist (S3/S4) is opt-in per session (``config`` with
  ``interview: true``). Final segments are queued to one assist worker that
  coalesces lines the same way; forced ``assist`` messages reuse the stored final
  text by id. Assist uses its own engine (S8), started lazily when interview mode
  is turned on, so translation and assist run in parallel instead of sharing one
  engine lock.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import numpy as np

from .assist import build_assist_prompt, parse_assist_reply
from .config import SUPPORTED_LANGS, Settings
from .segmenter import SAMPLE_RATE, AudioHistory, EnergyVAD
from .streaming import Line, LineBuilder, LocalAgreement, Word, pick_text, synth_words
from .stt import SpeechToText
from .stt.base import looks_like_noise
from .translate import Translator

log = logging.getLogger(__name__)

Send = Callable[[dict], Awaitable[None]]
Status = Callable[[], str]

IDLE, LISTENING, PAUSED, STOPPING = "idle", "listening", "paused", "stopping"
CONTEXT_LINES = 2  # committed lines sent to the translator as context
ASSIST_CONTEXT_LINES = 6  # recent lines sent to the interview assistant as context
PASS = "pass"
FLUSH = "flush"
MIN_PASS_AUDIO_S = 0.2  # never send a shorter window to the model
FINAL_START_PAD_S = 0.35  # a little audio before the line's first word
FINAL_END_PAD_S = 0.45  # and after its last one, so it is not cut in half
FINAL_MIN_AUDIO_S = 0.5  # a few hundred ms are not worth a pass (S4: whisper hallucinates)
HISTORY_MARGIN_S = 2.0  # audio kept beyond one window, for the final pass
STT_NOT_READY = {
    "loading": ("not_ready", "modelo cargando…"),
    "error": ("stt_error", "el modelo de transcripción no está disponible"),
}


@dataclass
class _FinalJob:
    line: Line
    limit_end: float  # the next line's first word: the final span never reaches it
    shown: str  # text already sent as ``provisional`` ("" = nothing was shown)


@dataclass
class _Line:
    id: int
    text: str
    lang: str | None
    start: float
    end: float
    target_lang: str


@dataclass
class _AssistJob:
    id: int
    text: str
    forced: bool = False


class ListeningSession:
    def __init__(
        self,
        *,
        settings: Settings,
        stt: SpeechToText,
        translator: Translator,
        send: Send,
        stt_status: Status = lambda: "ready",
        profile: str = "",
        answer_lang: str = "es",
        assist: object | None = None,
    ) -> None:
        self._settings = settings
        self._stt = stt
        self._translator = translator
        self._assist = assist
        self._assist_active = False
        self._assist_start_task: asyncio.Task | None = None
        self._send = send
        self._stt_status = stt_status
        self.state = IDLE
        self.target_lang = "es"
        self.source_lang: str | None = None  # None = auto-detect
        self.interview = False
        self.answer_lang = answer_lang if answer_lang in SUPPORTED_LANGS else "es"
        self._profile = profile or ""
        self._agreement = LocalAgreement(max_window_s=settings.max_window_s)
        self._vad = EnergyVAD(min_silence_ms=settings.min_silence_ms)
        self._lines = LineBuilder()
        self._buffer = np.zeros(0, dtype=np.float32)  # audio from window_start onwards
        # The final pass needs a line's whole span, which may start before the
        # window (S2), so a little more audio than one window is kept aside.
        self._audio = AudioHistory(keep_s=settings.max_window_s + HISTORY_MARGIN_S)
        self._finals: deque[str] = deque(maxlen=CONTEXT_LINES)  # final texts, as prompt context
        self._heard_until = 0.0  # audio already covered by a final pass (no overlap)
        self._buffer_start = 0.0
        self._last_pass_end = 0.0
        self._flush_queued = False
        self._stt_q: asyncio.Queue[str] = asyncio.Queue()
        self._final_q: asyncio.Queue[_FinalJob] = asyncio.Queue()
        self._tr_q: asyncio.Queue[_Line] = asyncio.Queue()
        self._history: deque[str] = deque(maxlen=CONTEXT_LINES)
        self._assist_q: asyncio.Queue[_AssistJob] = asyncio.Queue()
        self._assist_history: deque[str] = deque(maxlen=ASSIST_CONTEXT_LINES)
        self._line_text: dict[int, str] = {}
        self._workers = [
            asyncio.create_task(self._stt_worker()),
            asyncio.create_task(self._final_worker()),
            asyncio.create_task(self._translate_worker()),
            asyncio.create_task(self._assist_worker()),
        ]

    # -- control messages -------------------------------------------------

    async def handle_control(self, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "start":
            self._apply_langs(msg)
            self._apply_interview(msg)
            await self._sync_assist_interest()
            if not await self._stt_ready():
                return
            if self.state in (IDLE, STOPPING):
                self._reset_stream()
            await self._set_state(LISTENING)
        elif kind == "pause":
            if self.state == LISTENING:
                await self._set_state(PAUSED)  # drop frames still in flight
                await self._request_flush()
                await self._final_q.join()  # a paused client sees the line's final text
                self._vad.reset()
        elif kind == "resume":
            if self.state == PAUSED:
                self._skip_silence()
                await self._set_state(LISTENING)
        elif kind == "stop":
            await self.stop()
        elif kind == "config":
            self._apply_langs(msg)
            self._apply_interview(msg)
            await self._sync_assist_interest()
            await self._send(
                {
                    "type": "config",
                    "targetLang": self.target_lang,
                    "sourceLang": self.source_lang or "auto",
                    "interview": self.interview,
                    "answerLang": self.answer_lang,
                }
            )
        elif kind == "assist":
            await self._force_assist(msg)
        elif kind == "ping":
            await self._send({"type": "pong"})
        else:
            await self._send({"type": "error", "message": f"unknown message type: {kind!r}"})

    async def _stt_ready(self) -> bool:
        """Refuse to start while the model is not usable (S2: no hidden backlog)."""
        status = self._stt_status()
        if status == "ready":
            return True
        code, message = STT_NOT_READY.get(status, STT_NOT_READY["loading"])
        await self._send({"type": "error", "scope": "stt", "code": code, "message": message})
        return False

    def _apply_langs(self, msg: dict) -> None:
        target = msg.get("targetLang")
        if target in SUPPORTED_LANGS:
            self.target_lang = target
        if "sourceLang" in msg:
            source = msg.get("sourceLang")
            self.source_lang = source if source in SUPPORTED_LANGS else None

    def _apply_interview(self, msg: dict) -> None:
        if "interview" in msg and isinstance(msg.get("interview"), bool):
            self.interview = msg["interview"]
        answer_lang = msg.get("answerLang")
        if isinstance(answer_lang, str) and answer_lang in SUPPORTED_LANGS:
            self.answer_lang = answer_lang

    async def _sync_assist_interest(self) -> None:
        """Register/unregister this session with the lazy second engine (S8)."""
        if self._assist is None:
            return
        if self.interview and not self._assist_active:
            self._assist_active = True
            acquire = getattr(self._assist, "acquire", None)
            if callable(acquire):
                acquire()
            self._spawn_assist_start()
        elif not self.interview and self._assist_active:
            self._assist_active = False
            release = getattr(self._assist, "release", None)
            if callable(release):
                await release()

    def _spawn_assist_start(self) -> None:
        ensure = getattr(self._assist, "ensure", None)
        if not callable(ensure):
            return
        if self._assist_start_task is not None and not self._assist_start_task.done():
            return

        async def run() -> None:
            try:
                await ensure()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("assist engine failed to start: %s", exc)

        self._assist_start_task = asyncio.create_task(run())

    async def _force_assist(self, msg: dict) -> None:
        line_id = msg.get("id")
        if not isinstance(line_id, int) or isinstance(line_id, bool):
            await self._send(
                {"type": "error", "scope": "assist", "id": line_id, "message": "assist needs a segment id"}
            )
            return
        if not self.interview:
            await self._send(
                {"type": "error", "scope": "assist", "id": line_id, "message": "interview mode is off"}
            )
            return
        text = self._line_text.get(line_id)
        if text is None:
            await self._send(
                {
                    "type": "error",
                    "scope": "assist",
                    "id": line_id,
                    "message": f"unknown segment id: {line_id}",
                }
            )
            return
        await self._sync_assist_interest()
        self._assist_q.put_nowait(_AssistJob(id=line_id, text=text, forced=True))

    async def stop(self) -> None:
        if self.state in (IDLE, STOPPING):
            return
        await self._set_state(STOPPING)
        await self._request_flush()
        # Every closed line gets its final pass, then its translation, before idle.
        await self._final_q.join()
        await self._tr_q.join()
        await self._assist_q.join()
        self._reset_stream()
        await self._set_state(IDLE)

    async def close(self) -> None:
        for worker in self._workers:
            worker.cancel()
        if self._assist_start_task is not None:
            self._assist_start_task.cancel()
        for worker in self._workers:
            with contextlib.suppress(asyncio.CancelledError):
                await worker
        if self._assist_start_task is not None:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._assist_start_task
            self._assist_start_task = None
        # Workers are gone: an item still queued would keep a stop()/pause()
        # awaiting its join() forever, so mark every one of them done.
        for queue in (self._stt_q, self._final_q, self._tr_q, self._assist_q):
            while not queue.empty():
                queue.get_nowait()
                queue.task_done()
        if self._assist_active and self._assist is not None:
            self._assist_active = False
            release = getattr(self._assist, "release", None)
            if callable(release):
                await release()

    # -- audio ------------------------------------------------------------

    def handle_audio(self, pcm16: bytes) -> None:
        if self.state != LISTENING:
            return  # paused/stopped: frames in flight are dropped on purpose
        if len(pcm16) % 2:
            pcm16 = pcm16[:-1]
        samples = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0
        self._buffer = np.concatenate([self._buffer, samples])
        self._audio.push(samples)
        self._agreement.add_audio(len(samples) / SAMPLE_RATE)
        self._vad.push(samples)

        if self._vad.take_boundary():
            self._schedule(FLUSH)  # a pause flushes the committed tail
        elif self._agreement.should_force():
            self._schedule(FLUSH)  # window cap: commit everything and start over
        elif self._agreement.audio_end - self._last_pass_end >= max(
            self._settings.stream_interval_s, self._settings.min_pass_audio_s
        ):
            # S4: a live pass needs ~1 s of new speech; shorter windows hallucinate.
            self._schedule(PASS)

    def _schedule(self, kind: str) -> None:
        if kind == FLUSH:
            if self._flush_queued:
                return
            self._flush_queued = True
            self._stt_q.put_nowait(FLUSH)
        elif self._stt_q.empty():
            # At most one pass waits: more audio simply widens the next window.
            self._stt_q.put_nowait(PASS)

    async def _request_flush(self) -> None:
        self._schedule(FLUSH)
        await self._stt_q.join()

    # -- streaming state --------------------------------------------------

    def _reset_stream(self) -> None:
        self._agreement = LocalAgreement(max_window_s=self._settings.max_window_s)
        self._vad.reset()
        self._lines.reset()
        self._buffer = np.zeros(0, dtype=np.float32)
        self._audio.reset()
        self._finals.clear()
        self._heard_until = 0.0
        self._buffer_start = 0.0
        self._last_pass_end = 0.0

    def _skip_silence(self) -> None:
        """Resume: the gap while paused was never heard, so do not transcribe it."""
        self._vad.reset()
        self._agreement.window_start = self._agreement.audio_end
        self._drop_before(self._agreement.audio_end)
        self._last_pass_end = self._agreement.audio_end

    def _drop_before(self, at: float) -> None:
        drop = at - self._buffer_start
        if drop <= 0:
            return
        cut = min(int(drop * SAMPLE_RATE), len(self._buffer))
        self._buffer = self._buffer[cut:]
        self._buffer_start += cut / SAMPLE_RATE

    def _lang(self) -> str | None:
        return self.source_lang or self._agreement.language

    @staticmethod
    def _wire_lang(lang: str | None) -> str:
        return lang or "auto"

    # -- transcription worker --------------------------------------------

    async def _stt_worker(self) -> None:
        while True:
            kind = await self._stt_q.get()
            try:
                if kind == FLUSH:
                    self._flush_queued = False
                elif self._flush_queued:
                    # A flush is already waiting: it transcribes (and force-commits)
                    # exactly the same audio, so this live pass is wasted work.
                    continue
                await self._run_pass(flush=kind == FLUSH)
            except Exception as exc:  # keep listening even if one pass fails
                log.exception("transcription failed")
                await self._safe_send({"type": "error", "scope": "stt", "message": str(exc)})
            finally:
                self._stt_q.task_done()

    async def _run_pass(self, *, flush: bool) -> None:
        loop = asyncio.get_running_loop()
        window_s = len(self._buffer) / SAMPLE_RATE
        speech = self._vad.consume_speech()
        new_audio = self._agreement.audio_end - self._last_pass_end
        # A flush is the line's last chance (pause, stop, window cap): it only
        # needs voiced audio, or a short utterance would be lost for good.
        interval = max(self._settings.stream_interval_s, self._settings.min_pass_audio_s)
        min_new = MIN_PASS_AUDIO_S if flush else interval
        closed: list[Line] = []
        partial = ""
        lang = self._lang()

        if window_s >= MIN_PASS_AUDIO_S and new_audio >= min_new and speech:
            call = functools.partial(
                self._stt.transcribe_words,
                self._buffer.copy(),
                language=lang,
                initial_prompt=self._agreement.prompt() or None,
            )
            started = loop.time()
            result = await loop.run_in_executor(None, call)
            if looks_like_noise(result):  # S4: not speech, nothing to agree on
                log.debug(
                    "stt pass dropped (no_speech=%s logprob=%s ratio=%s)",
                    result.no_speech_prob,
                    result.avg_logprob,
                    result.compression_ratio,
                )
                words: list[Word] = []
            else:
                words = result.words or synth_words(result.text, window_s)
            update = self._agreement.update(words, force=flush, language=result.language)
            lang = self._lang()  # first pass of an utterance: the model detected it
            closed += self._lines.add(update.committed, lang=lang)
            partial = update.partial
            log.debug(
                "stt pass window=%.2fs new=%.2fs took=%.3fs words=%d committed=%d",
                window_s,
                new_audio,
                loop.time() - started,
                len(words),
                len(update.committed),
            )
        else:
            log.debug(
                "stt pass skipped flush=%s window=%.2fs new=%.2fs speech=%s vad=%s",
                flush,
                window_s,
                new_audio,
                speech,
                self._vad.diagnostics(),
            )
        if window_s >= MIN_PASS_AUDIO_S or flush:
            # Counted as heard either way: a silent window is not retried over and over.
            self._last_pass_end = self._agreement.audio_end

        if flush:
            leftover = self._agreement.flush()
            # ``flush`` resets language detection for the next utterance; this pass
            # still belongs to the one that just ended.
            closed += self._lines.add(leftover, lang=lang)
            tail = self._lines.take(lang=lang)
            if tail is not None:
                closed.append(tail)
            partial = ""

        await self._close_lines(closed)
        if flush or self._lines.text or partial:
            await self._emit_partial(partial, lang)
        self._drop_before(self._agreement.window_start)

    # -- second pass -----------------------------------------------------

    async def _close_lines(self, lines: list[Line]) -> None:
        """Show every line that just closed now, and queue its final pass (S2, S7)."""
        if not lines:
            return
        # The next line's first words bound the span: the end padding must never
        # swallow them, or the same words would be committed twice.
        # Each line is bounded by the line closed right after it (R3-001); the last
        # one by the uncommitted tail. Both are fixed now, while the live state is.
        pending = self._agreement.pending
        tail_end = pending[0].start if pending else self._agreement.audio_end
        for index, line in enumerate(lines):
            limit_end = lines[index + 1].start if index + 1 < len(lines) else tail_end
            draft = pick_text(final=None, first=line.text)
            if draft:
                await self._emit_provisional(line, draft)
            self._final_q.put_nowait(_FinalJob(line=line, limit_end=limit_end, shown=draft))

    async def _final_worker(self) -> None:
        while True:
            job = await self._final_q.get()
            try:
                await self._finish_line(job.line, limit_end=job.limit_end, shown=job.shown)
            except asyncio.CancelledError:
                raise
            except Exception:  # keep finishing the next lines even if one fails
                log.exception("closing line %d failed", job.line.id)
            finally:
                self._final_q.task_done()

    async def _finish_line(self, line: Line, *, limit_end: float, shown: str = "") -> None:
        """Emit one closed line with its final (second-pass) text (S2).

        A line already shown as ``provisional`` always gets its ``segment``: the
        client has no way to retract a row, so it must never be left dangling.
        """

        try:
            final = await self._final_text(line, limit_end=limit_end)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # a failed second pass never loses an agreed line (R3-002)
            log.warning("final pass failed for line %d, keeping the first pass: %s", line.id, exc)
            final = None
        text = pick_text(final=final, first=line.text) or shown
        if final is None and text:
            # The first pass stands (error, over-window or noisy second pass): its audio
            # still counts as heard and its text as context, or the next line's final
            # pass would re-hear this tail and lose the prompt.
            self._heard_until = max(self._heard_until, min(line.end + FINAL_END_PAD_S, limit_end))
            self._finals.append(text)
        if not text:
            log.debug("line %d dropped, no usable text (%r)", line.id, line.text)
            return
        log.debug("line %d closed: %r", line.id, text)
        await self._emit_line(line, text)

    async def _final_text(self, line: Line, *, limit_end: float) -> str | None:
        """Re-transcribe one closed line as a whole; ``None`` = keep the first pass."""
        span = self._span(line, limit_end=limit_end)
        if span is None:
            return None  # longer than one window: the first pass stands (R3-003)
        start, end = span
        if start < self._audio.start:
            # The final pass fell so far behind that this audio is gone: a cut
            # span would replace the line with its tail, so the first pass stands.
            log.warning("final pass line=%d skipped, audio %.2f already dropped", line.id, start)
            return None
        audio = self._audio.slice(start, end)
        if len(audio) < FINAL_MIN_AUDIO_S * SAMPLE_RATE:
            return None  # too short to be worth a second pass
        loop = asyncio.get_running_loop()
        call = functools.partial(
            self._stt.transcribe_final,
            audio,
            language=line.lang or self._lang(),
            initial_prompt=self._final_prompt(),
        )
        started = loop.time()
        result = await loop.run_in_executor(None, call)
        self._heard_until = max(self._heard_until, end)
        log.debug(
            "final pass line=%d span=%.2f..%.2f (%.2fs) took=%.3fs first=%r final=%r",
            line.id,
            start,
            end,
            len(audio) / SAMPLE_RATE,
            loop.time() - started,
            line.text,
            result.text,
        )
        if looks_like_noise(result):
            return None
        # Garbage never becomes prompt context for the next line.
        text = pick_text(final=result.text, first="")
        if not text:
            return None
        self._finals.append(text)
        return text

    def _span(self, line: Line, *, limit_end: float) -> tuple[float, float] | None:
        """Audio of a line: its own first word to its last, padded, at most one window.

        The padding never reaches into the audio the previous final pass already
        covered: re-hearing it would duplicate its last words in this line.
        """
        end = min(line.end + FINAL_END_PAD_S, limit_end, self._agreement.audio_end)
        start = max(line.start - FINAL_START_PAD_S, self._heard_until)
        if end - start > self._settings.max_window_s:
            # The pass could not hear the whole line (it would replace the line with
            # its tail): `None` keeps the first-pass text.
            return None
        return start, end

    def _final_prompt(self) -> str | None:
        text = " ".join(self._finals)[-240:].strip()
        return text or None

    async def _emit_provisional(self, line: Line, text: str) -> None:
        await self._send(
            {
                "type": "provisional",
                "id": line.id,
                "text": text,
                "lang": self._wire_lang(line.lang),
                "start": round(line.start, 2),
                "end": round(line.end, 2),
            }
        )

    async def _emit_line(self, line: Line, text: str) -> None:
        self._line_text[line.id] = text
        await self._send(
            {
                "type": "segment",
                "id": line.id,
                "text": text,
                "lang": self._wire_lang(line.lang),
                "start": round(line.start, 2),
                "end": round(line.end, 2),
            }
        )
        self._tr_q.put_nowait(
            _Line(
                id=line.id,
                text=text,
                lang=line.lang,
                start=line.start,
                end=line.end,
                target_lang=self.target_lang,
            )
        )
        if self.interview:
            self._assist_q.put_nowait(_AssistJob(id=line.id, text=text))

    async def _emit_partial(self, tail: str, lang: str | None) -> None:
        if not tail and not self._lines.text:
            return
        await self._send(
            {
                "type": "partial",
                "id": self._lines.id,
                "text": tail,
                "stable": self._lines.text,
                "lang": self._wire_lang(lang),
            }
        )

    # -- translation worker ----------------------------------------------

    async def _translate_worker(self) -> None:
        while True:
            group = [await self._tr_q.get()]
            # Coalesce everything that was committed while the model was busy:
            # one request for all of it, so the backlog can never grow.
            while not self._tr_q.empty():
                group.append(self._tr_q.get_nowait())
            try:
                await self._translate(group)
            finally:
                for _ in group:
                    self._tr_q.task_done()

    async def _translate(self, group: list[_Line]) -> None:
        target = group[0].target_lang
        # The last committed lines travel as context; they are not translated.
        context = list(self._history)
        self._history.extend(line.text for line in group)

        for line in group:
            if line.lang == target:
                # Already in the target language: show it as-is, no model call.
                await self._send(
                    {
                        "type": "translation",
                        "ids": [line.id],
                        "id": line.id,
                        "text": line.text,
                        "targetLang": target,
                        "skipped": True,
                    }
                )

        pending = [line for line in group if line.lang != target]
        if not pending:
            return
        ids = [line.id for line in pending]
        text = " ".join(line.text for line in pending)
        source_lang = pending[0].lang if all(line.lang == pending[0].lang for line in pending) else None

        async def on_delta(delta: str) -> None:
            await self._send({"type": "translation_delta", "ids": ids, "id": ids[-1], "delta": delta})

        try:
            translated = await self._translator.translate(
                text,
                target_lang=target,
                source_lang=source_lang,
                context=context,
                on_delta=on_delta,
            )
        except Exception as exc:
            log.warning("translation failed: %s", exc)
            await self._safe_send(
                {"type": "error", "scope": "translate", "ids": ids, "id": ids[-1], "message": str(exc)}
            )
            return
        await self._send(
            {"type": "translation", "ids": ids, "id": ids[-1], "text": translated, "targetLang": target}
        )

    # -- interview assist worker (S3/S4) ----------------------------------

    async def _assist_worker(self) -> None:
        while True:
            jobs = [await self._assist_q.get()]
            # Same coalescing rule as translation: lines that arrived while the
            # engine was busy travel together in one follow-up request.
            while not self._assist_q.empty():
                jobs.append(self._assist_q.get_nowait())
            # A forced click on a line that was still waiting merges into that
            # line's job (forced wins) instead of processing the same id twice.
            group: list[_AssistJob] = []
            index: dict[int, int] = {}
            for job in jobs:
                if job.id in index:
                    current = group[index[job.id]]
                    group[index[job.id]] = _AssistJob(
                        id=current.id, text=current.text, forced=current.forced or job.forced
                    )
                else:
                    index[job.id] = len(group)
                    group.append(job)
            try:
                await self._run_assist(group)
            finally:
                for _ in jobs:
                    self._assist_q.task_done()

    async def _run_assist(self, group: list[_AssistJob]) -> None:
        for job in group:
            await self._send({"type": "assist_pending", "id": job.id})
        lang = self.answer_lang
        context = list(self._assist_history)
        self._assist_history.extend(job.text for job in group)
        text = "\n".join(job.text for job in group)
        forced = any(job.forced for job in group)
        prompt = build_assist_prompt(
            profile=self._profile,
            context=context,
            text=text,
            answer_lang=lang,
            forced=forced,
        )
        engine = self._assist if self._assist is not None else self._translator
        try:
            raw = await engine.complete(prompt)
        except Exception as exc:
            log.warning("assist failed: %s", exc)
            for job in group:
                await self._safe_send({"type": "error", "scope": "assist", "id": job.id, "message": str(exc)})
            return
        try:
            reply = parse_assist_reply(raw)
        except ValueError as exc:
            log.warning("assist reply rejected: %s", exc)
            for job in group:
                await self._safe_send({"type": "error", "scope": "assist", "id": job.id, "message": str(exc)})
            return
        for job in group:
            if not reply.is_question and not job.forced:
                await self._send({"type": "assist_skip", "id": job.id})
                continue
            question = reply.question.strip() or job.text
            await self._send(
                {
                    "type": "assist",
                    "id": job.id,
                    "question": question,
                    "points": list(reply.points),
                    "answer": reply.answer,
                    "lang": lang,
                    "forced": job.forced,
                }
            )

    # -- helpers ----------------------------------------------------------

    async def _set_state(self, state: str) -> None:
        self.state = state
        await self._send({"type": "state", "state": state})

    async def _safe_send(self, msg: dict) -> None:
        with contextlib.suppress(Exception):
            await self._send(msg)
