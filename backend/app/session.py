"""One listening session per WebSocket: streaming transcription + translation.

Pipeline::

    PCM frames ─▶ rolling window + energy VAD ─▶ STT pass (executor, never two at once)
                                             └─▶ LocalAgreement ─┬─▶ "partial"  (unstable tail)
                                                                 └─▶ "segment"  (committed line)
                                                                          └─▶ translator worker
                                                                                ├─▶ "translation_delta"
                                                                                └─▶ "translation"

Design notes
------------
* A pass is never queued twice: new audio while a pass runs just makes the next
  pass take a larger window, so a slow model cannot build a backlog.
* Transcription runs in the default executor, so the event loop keeps receiving
  audio (and delivering translations) while the model works.
* Committed lines go to a single translator worker. Lines committed while a
  translation is running are coalesced into ONE follow-up request whose
  ``translation``/``translation_delta`` messages carry every line id (``ids``),
  so latency stays bounded instead of queueing.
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

from .config import SUPPORTED_LANGS, Settings
from .segmenter import SAMPLE_RATE, EnergyVAD
from .streaming import Line, LineBuilder, LocalAgreement, synth_words
from .stt import SpeechToText
from .translate import Translator

log = logging.getLogger(__name__)

Send = Callable[[dict], Awaitable[None]]
Status = Callable[[], str]

IDLE, LISTENING, PAUSED, STOPPING = "idle", "listening", "paused", "stopping"
CONTEXT_LINES = 2  # committed lines sent to the translator as context
PASS = "pass"
FLUSH = "flush"
MIN_PASS_AUDIO_S = 0.2  # never send a shorter window to the model
STT_NOT_READY = {
    "loading": ("not_ready", "modelo cargando…"),
    "error": ("stt_error", "el modelo de transcripción no está disponible"),
}


@dataclass
class _Line:
    id: int
    text: str
    lang: str | None
    start: float
    end: float
    target_lang: str


class ListeningSession:
    def __init__(
        self,
        *,
        settings: Settings,
        stt: SpeechToText,
        translator: Translator,
        send: Send,
        stt_status: Status = lambda: "ready",
    ) -> None:
        self._settings = settings
        self._stt = stt
        self._translator = translator
        self._send = send
        self._stt_status = stt_status
        self.state = IDLE
        self.target_lang = "es"
        self.source_lang: str | None = None  # None = auto-detect
        self._agreement = LocalAgreement(max_window_s=settings.max_window_s)
        self._vad = EnergyVAD(min_silence_ms=settings.min_silence_ms)
        self._lines = LineBuilder()
        self._buffer = np.zeros(0, dtype=np.float32)  # audio from window_start onwards
        self._buffer_start = 0.0
        self._last_pass_end = 0.0
        self._flush_queued = False
        self._stt_q: asyncio.Queue[str] = asyncio.Queue()
        self._tr_q: asyncio.Queue[_Line] = asyncio.Queue()
        self._history: deque[str] = deque(maxlen=CONTEXT_LINES)
        self._workers = [
            asyncio.create_task(self._stt_worker()),
            asyncio.create_task(self._translate_worker()),
        ]

    # -- control messages -------------------------------------------------

    async def handle_control(self, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "start":
            self._apply_langs(msg)
            if not await self._stt_ready():
                return
            if self.state in (IDLE, STOPPING):
                self._reset_stream()
            await self._set_state(LISTENING)
        elif kind == "pause":
            if self.state == LISTENING:
                await self._set_state(PAUSED)  # drop frames still in flight
                await self._request_flush()
                self._vad.reset()
        elif kind == "resume":
            if self.state == PAUSED:
                self._skip_silence()
                await self._set_state(LISTENING)
        elif kind == "stop":
            await self.stop()
        elif kind == "config":
            self._apply_langs(msg)
            await self._send({"type": "config", "targetLang": self.target_lang, "sourceLang": self.source_lang or "auto"})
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

    async def stop(self) -> None:
        if self.state in (IDLE, STOPPING):
            return
        await self._set_state(STOPPING)
        await self._request_flush()
        # Let every committed line finish translating before reporting idle.
        await self._tr_q.join()
        self._reset_stream()
        await self._set_state(IDLE)

    async def close(self) -> None:
        for worker in self._workers:
            worker.cancel()
        for worker in self._workers:
            with contextlib.suppress(asyncio.CancelledError):
                await worker

    # -- audio ------------------------------------------------------------

    def handle_audio(self, pcm16: bytes) -> None:
        if self.state != LISTENING:
            return  # paused/stopped: frames in flight are dropped on purpose
        if len(pcm16) % 2:
            pcm16 = pcm16[:-1]
        samples = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0
        self._buffer = np.concatenate([self._buffer, samples])
        self._agreement.add_audio(len(samples) / SAMPLE_RATE)
        self._vad.push(samples)

        if self._vad.take_boundary():
            self._schedule(FLUSH)  # a pause flushes the committed tail
        elif self._agreement.should_force():
            self._schedule(FLUSH)  # window cap: commit everything and start over
        elif self._agreement.audio_end - self._last_pass_end >= self._settings.stream_interval_s:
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
        committed: list[Line] = []
        partial = ""
        lang = self._lang()

        if window_s >= MIN_PASS_AUDIO_S and new_audio >= MIN_PASS_AUDIO_S and speech:
            call = functools.partial(
                self._stt.transcribe_words,
                self._buffer.copy(),
                language=lang,
                initial_prompt=self._agreement.prompt() or None,
            )
            started = loop.time()
            result = await loop.run_in_executor(None, call)
            words = result.words or synth_words(result.text, window_s)
            update = self._agreement.update(words, force=flush, language=result.language)
            lang = self._lang()  # first pass of an utterance: the model detected it
            committed = self._lines.add(update.committed, lang=lang)
            partial = update.partial
            log.debug(
                "stt pass window=%.2fs new=%.2fs took=%.3fs words=%d committed=%d",
                window_s,
                new_audio,
                loop.time() - started,
                len(words),
                len(update.committed),
            )
        if window_s >= MIN_PASS_AUDIO_S or flush:
            # Counted as heard either way: a silent window is not retried over and over.
            self._last_pass_end = self._agreement.audio_end

        if flush:
            leftover = self._agreement.flush()
            # ``flush`` resets language detection for the next utterance; this pass
            # still belongs to the one that just ended.
            committed += self._lines.add(leftover, lang=lang)
            tail = self._lines.take(lang=lang)
            if tail is not None:
                committed.append(tail)
            partial = ""

        for line in committed:
            await self._emit_line(line)
        if flush or self._lines.text or partial:
            await self._emit_partial(partial, lang)
        self._drop_before(self._agreement.window_start)

    async def _emit_line(self, line: Line) -> None:
        await self._send(
            {
                "type": "segment",
                "id": line.id,
                "text": line.text,
                "lang": self._wire_lang(line.lang),
                "start": round(line.start, 2),
                "end": round(line.end, 2),
            }
        )
        self._tr_q.put_nowait(
            _Line(
                id=line.id,
                text=line.text,
                lang=line.lang,
                start=line.start,
                end=line.end,
                target_lang=self.target_lang,
            )
        )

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

    # -- helpers ----------------------------------------------------------

    async def _set_state(self, state: str) -> None:
        self.state = state
        await self._send({"type": "state", "state": state})

    async def _safe_send(self, msg: dict) -> None:
        with contextlib.suppress(Exception):
            await self._send(msg)
