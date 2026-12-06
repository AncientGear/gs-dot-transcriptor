"""One listening session per WebSocket: play / pause / stop over a live stream.

Pipeline::

    PCM frames ─▶ Segmenter ─▶ stt queue ─▶ STT worker ─▶ "segment" event
                                                     └─▶ translate queue ─▶ translator worker
                                                                            ├─▶ "translation_delta"
                                                                            └─▶ "translation"

STT and translation run in separate workers so a slow model call never stops
new speech from being transcribed.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .config import SUPPORTED_LANGS, Settings
from .segmenter import Segment, Segmenter
from .stt import SpeechToText
from .translate import Translator

log = logging.getLogger(__name__)

Send = Callable[[dict], Awaitable[None]]

IDLE, LISTENING, PAUSED, STOPPING = "idle", "listening", "paused", "stopping"
CONTEXT_SEGMENTS = 2


@dataclass
class _Utterance:
    id: int
    text: str
    lang: str | None
    target_lang: str


class ListeningSession:
    def __init__(self, *, settings: Settings, stt: SpeechToText, translator: Translator, send: Send) -> None:
        self._settings = settings
        self._stt = stt
        self._translator = translator
        self._send = send
        self.state = IDLE
        self.target_lang = "es"
        self.source_lang: str | None = None  # None = auto-detect
        self._segmenter = self._new_segmenter()
        self._stt_q: asyncio.Queue[Segment | None] = asyncio.Queue()
        self._tr_q: asyncio.Queue[_Utterance | None] = asyncio.Queue()
        self._history: deque[str] = deque(maxlen=CONTEXT_SEGMENTS)
        self._next_id = 1
        self._workers = [
            asyncio.create_task(self._stt_worker()),
            asyncio.create_task(self._translate_worker()),
        ]

    def _new_segmenter(self) -> Segmenter:
        return Segmenter(
            min_silence_ms=self._settings.min_silence_ms,
            max_segment_s=self._settings.max_segment_s,
        )

    # -- control messages -------------------------------------------------

    async def handle_control(self, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "start":
            self._apply_langs(msg)
            if self.state in (IDLE, STOPPING):
                self._segmenter = self._new_segmenter()
                self._history.clear()
            else:
                self._segmenter.reset_clock()
            await self._set_state(LISTENING)
        elif kind == "pause":
            if self.state == LISTENING:
                self._flush()
                await self._set_state(PAUSED)
        elif kind == "resume":
            if self.state == PAUSED:
                self._segmenter.reset_clock()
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
        self._flush()
        await self._set_state(STOPPING)
        # Let everything already heard finish before reporting idle.
        await self._stt_q.join()
        await self._tr_q.join()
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
        for seg in self._segmenter.push(pcm16):
            self._stt_q.put_nowait(seg)

    def _flush(self) -> None:
        seg = self._segmenter.flush()
        if seg is not None:
            self._stt_q.put_nowait(seg)

    # -- workers ----------------------------------------------------------

    async def _stt_worker(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            seg = await self._stt_q.get()
            try:
                if seg is None:
                    continue
                result = await loop.run_in_executor(None, self._stt.transcribe, seg.audio, self.source_lang)
                text = result.text.strip()
                if not text:
                    continue
                utt = _Utterance(id=self._next_id, text=text, lang=result.language, target_lang=self.target_lang)
                self._next_id += 1
                await self._send(
                    {
                        "type": "segment",
                        "id": utt.id,
                        "text": text,
                        "lang": utt.lang,
                        "start": round(seg.start_s, 2),
                        "end": round(seg.end_s, 2),
                    }
                )
                self._tr_q.put_nowait(utt)
            except Exception as exc:  # keep listening even if one segment fails
                log.exception("transcription failed")
                await self._safe_send({"type": "error", "scope": "stt", "message": str(exc)})
            finally:
                self._stt_q.task_done()

    async def _translate_worker(self) -> None:
        while True:
            utt = await self._tr_q.get()
            try:
                if utt is None:
                    continue
                await self._translate(utt)
            finally:
                self._tr_q.task_done()

    async def _translate(self, utt: _Utterance) -> None:
        context = list(self._history)
        self._history.append(utt.text)
        if utt.lang == utt.target_lang:
            # Already in the target language: show it as-is, no model call.
            await self._send({"type": "translation", "id": utt.id, "text": utt.text, "targetLang": utt.target_lang, "skipped": True})
            return

        async def on_delta(delta: str) -> None:
            await self._send({"type": "translation_delta", "id": utt.id, "delta": delta})

        try:
            text = await self._translator.translate(
                utt.text,
                target_lang=utt.target_lang,
                source_lang=utt.lang,
                context=context,
                on_delta=on_delta,
            )
        except Exception as exc:
            log.warning("translation failed: %s", exc)
            await self._safe_send({"type": "error", "scope": "translate", "id": utt.id, "message": str(exc)})
            return
        await self._send({"type": "translation", "id": utt.id, "text": text, "targetLang": utt.target_lang})

    # -- helpers ----------------------------------------------------------

    async def _set_state(self, state: str) -> None:
        self.state = state
        await self._send({"type": "state", "state": state})

    async def _safe_send(self, msg: dict) -> None:
        with contextlib.suppress(Exception):
            await self._send(msg)
