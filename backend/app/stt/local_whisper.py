"""Offline transcription with faster-whisper (CTranslate2)."""

from __future__ import annotations

import logging
import threading

import numpy as np

from .base import Transcript

log = logging.getLogger(__name__)


class LocalWhisper:
    def __init__(self, *, model: str, device: str, compute_type: str) -> None:
        self.name = f"local:faster-whisper/{model}"
        self._model_name = model
        self._device = device
        self._compute_type = compute_type
        self._model = None
        self._lock = threading.Lock()  # CTranslate2 models are not re-entrant per instance

    def load(self) -> None:
        if self._model is not None:
            return
        from faster_whisper import WhisperModel

        compute_type = self._compute_type
        if compute_type == "default":
            compute_type = "int8" if self._device in ("cpu", "auto") else "float16"
        log.info("loading faster-whisper %s (device=%s, compute=%s)", self._model_name, self._device, compute_type)
        try:
            model = WhisperModel(self._model_name, device=self._device, compute_type=compute_type)
            # CUDA libraries (cuBLAS/cuDNN) load lazily: a GPU that is detected but
            # unusable only fails on the first transcription, so prove it here.
            list(model.transcribe(np.zeros(16_000, dtype=np.float32), language="en")[0])
        except (RuntimeError, ValueError, OSError) as exc:
            if self._device == "cpu":
                raise
            log.warning("faster-whisper on %s failed (%s); falling back to CPU", self._device, exc)
            model = WhisperModel(self._model_name, device="cpu", compute_type="int8")
        self._model = model

    def transcribe(self, audio: np.ndarray, language: str | None) -> Transcript:
        self.load()
        with self._lock:
            segments, info = self._model.transcribe(
                audio,
                language=language,
                beam_size=1,
                vad_filter=True,
                condition_on_previous_text=False,
            )
            text = " ".join(s.text.strip() for s in segments).strip()
        return Transcript(text=text, language=language or info.language)
