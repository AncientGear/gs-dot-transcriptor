from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from ..streaming import Word

# Anti-hallucination thresholds (S4). Deliberately conservative: whisper
# reports these per segment, and only agreement between them (or one very
# strong signal) is allowed to throw text away.
NO_SPEECH_PROB = 0.7  # this much "no speech" ...
PAIRED_AVG_LOGPROB = -0.8  # ... plus this little confidence
AVG_LOGPROB_FLOOR = -1.5  # low confidence on its own
COMPRESSION_RATIO_CEILING = 2.4  # repeated text looped on itself


@dataclass
class Transcript:
    text: str
    language: str | None  # ISO 639-1 as detected, e.g. "en"
    words: list[Word] = field(default_factory=list)  # empty when the provider has no timings
    # Quality signals of the worst segment, when the provider reports them.
    no_speech_prob: float | None = None
    avg_logprob: float | None = None
    compression_ratio: float | None = None


def looks_like_noise(transcript: Transcript) -> bool:
    """True when whisper's own segment metrics say the text is not speech (S4)."""
    no_speech = transcript.no_speech_prob
    logprob = transcript.avg_logprob
    ratio = transcript.compression_ratio
    if ratio is not None and ratio >= COMPRESSION_RATIO_CEILING:
        return True
    if logprob is not None and logprob <= AVG_LOGPROB_FLOOR:
        return True
    return no_speech is not None and logprob is not None and no_speech >= NO_SPEECH_PROB and logprob <= PAIRED_AVG_LOGPROB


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

    def transcribe_final(
        self,
        audio: np.ndarray,
        *,
        language: str | None = None,
        initial_prompt: str | None = None,
    ) -> Transcript:
        """Blocking transcription of one whole closed line (S2: beam search, no timings)."""


__all__ = ["SpeechToText", "Transcript", "Word", "looks_like_noise"]
