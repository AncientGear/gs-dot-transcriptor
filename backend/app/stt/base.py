from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np


@dataclass
class Transcript:
    text: str
    language: str | None  # ISO 639-1 as detected, e.g. "en"


class SpeechToText(Protocol):
    name: str

    def load(self) -> None:
        """Warm up (download/load models). Called once, off the event loop."""

    def transcribe(self, audio: np.ndarray, language: str | None) -> Transcript:
        """Blocking transcription of 16 kHz mono float32 audio."""
