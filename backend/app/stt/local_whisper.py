"""Offline transcription with faster-whisper (CTranslate2).

The model loads exactly once per process: ``load()`` is guarded by a lock so two
concurrent callers (warm-up and the first session, say) wait for the same load
instead of racing for the same snapshot.
"""

from __future__ import annotations

import logging
import threading

import numpy as np

from ..streaming import Word
from .base import Transcript
from .cuda_libs import preload_cuda_libraries

log = logging.getLogger(__name__)

FINAL_BEAM_SIZE = 5  # S2: the second pass may spend more compute than a live pass
FINAL_TEMPERATURE = 0.0
LIVE_BEAM_SIZE = 1


def resolve_compute_type(device: str, compute_type: str) -> str:
    """Defaults per device: int8_float16 on GPU, int8 on CPU (L6 timings)."""
    if compute_type and compute_type != "default":
        return compute_type
    return "int8" if device == "cpu" else "int8_float16"


class LocalWhisper:
    def __init__(self, *, model: str, device: str, compute_type: str = "default") -> None:
        self.name = f"local:faster-whisper/{model}"
        self._model_name = model
        self._device = device
        self._compute_type = compute_type
        self._model = None
        self._load_lock = threading.Lock()  # one load, many waiters
        self._lock = threading.Lock()  # CTranslate2 models are not re-entrant per instance

    def load(self) -> None:
        if self._model is not None:
            return
        with self._load_lock:
            if self._model is not None:  # another caller finished while we waited
                return
            compute_type = resolve_compute_type(self._device, self._compute_type)
            if self._device != "cpu":
                # CUDA libs from pip must be in the process before CTranslate2 loads.
                preload_cuda_libraries()
            from faster_whisper import WhisperModel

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

    def transcribe(self, audio: np.ndarray, language: str | None = None) -> Transcript:
        return self._run(
            audio,
            language=language,
            initial_prompt=None,
            word_timestamps=False,
            beam_size=LIVE_BEAM_SIZE,
            temperature=None,
        )

    def transcribe_words(
        self,
        audio: np.ndarray,
        *,
        language: str | None = None,
        initial_prompt: str | None = None,
    ) -> Transcript:
        return self._run(
            audio,
            language=language,
            initial_prompt=initial_prompt,
            word_timestamps=True,
            beam_size=LIVE_BEAM_SIZE,
            temperature=None,
        )

    def transcribe_final(
        self,
        audio: np.ndarray,
        *,
        language: str | None = None,
        initial_prompt: str | None = None,
    ) -> Transcript:
        """Second pass over a whole closed line (S2): beam search, deterministic."""
        return self._run(
            audio,
            language=language,
            initial_prompt=initial_prompt,
            word_timestamps=False,
            beam_size=FINAL_BEAM_SIZE,
            temperature=FINAL_TEMPERATURE,
        )

    def _run(
        self,
        audio: np.ndarray,
        *,
        language: str | None,
        initial_prompt: str | None,
        word_timestamps: bool,
        beam_size: int,
        temperature: float | None,
    ) -> Transcript:
        self.load()
        options: dict = {
            "language": language,
            "beam_size": beam_size,
            "vad_filter": True,
            "condition_on_previous_text": False,
            "initial_prompt": initial_prompt or None,
            "word_timestamps": word_timestamps,
        }
        if temperature is not None:
            # Live passes leave it unset: faster-whisper then keeps its own
            # temperature fallback ladder, which is what makes them robust.
            options["temperature"] = temperature
        with self._lock:
            segments, info = self._model.transcribe(audio, **options)
            parts: list[str] = []
            words: list[Word] = []
            # The worst segment decides: one hallucinated segment is not hidden
            # behind a confident neighbour (S4).
            no_speech: float | None = None
            logprob: float | None = None
            ratio: float | None = None
            for segment in segments:
                parts.append(segment.text.strip())
                for word in getattr(segment, "words", None) or ():
                    words.append(Word(text=word.word.strip(), start=float(word.start), end=float(word.end)))
                no_speech = _worse(no_speech, getattr(segment, "no_speech_prob", None), max)
                logprob = _worse(logprob, getattr(segment, "avg_logprob", None), min)
                ratio = _worse(ratio, getattr(segment, "compression_ratio", None), max)
        return Transcript(
            text=" ".join(p for p in parts if p).strip(),
            language=language or info.language,
            words=words,
            no_speech_prob=no_speech,
            avg_logprob=logprob,
            compression_ratio=ratio,
        )


def _worse(current: float | None, value: float | None, pick) -> float | None:
    if value is None:
        return current
    value = float(value)
    return value if current is None else pick(current, value)
