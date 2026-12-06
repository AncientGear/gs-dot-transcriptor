from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from ..streaming import Word


@dataclass
class Transcript:
    text: str
    language: str | None  # ISO 639-1 as detected, e.g. "en"
    words: list[Word] = field(default_factory=list)  # empty when the provider has no timings


class SpeechToText(Protocol):
    name: str

    def load(self) -> None:
        """Warm up (download/load models). Called once, off the event loop."""

    def transcribe(self, audio: np.ndarray, language: str | None = None) -> Transcript:
        """Blocking transcription of 16 kHz mono float32 audio."""

    def transcribe_words(
        self,
        audio: np.ndarray,
        *,
        language: str | None = None,
        initial_prompt: str | None = None,
    ) -> Transcript:
        """Blocking transcription with per-word timings, for the streaming window."""


__all__ = ["SpeechToText", "Transcript", "Word"]
