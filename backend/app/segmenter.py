"""Energy voice-activity detection on a live PCM16 mono stream.

The browser streams 16 kHz mono PCM16 little-endian. Streaming transcription
never cuts the audio any more (that is what made translation wait for a pause),
but it still needs two facts from the energy envelope:

* **is somebody speaking?** — transcribing silence is what makes Whisper
  hallucinate ("Thanks for watching!"), so a window without speech is skipped;
* **did a speech run just end?** — a pause flushes the committed tail.

The noise floor adapts slowly, so a noisy room is not taken for speech.
"""

from __future__ import annotations

import numpy as np

SAMPLE_RATE = 16_000
FRAME_MS = 30
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000


class EnergyVAD:
    def __init__(
        self,
        *,
        min_silence_ms: int = 600,
        min_speech_ms: int = 200,
        min_threshold: float = 0.008,
    ) -> None:
        self.min_silence_frames = max(1, min_silence_ms // FRAME_MS)
        self.min_speech_frames = max(1, min_speech_ms // FRAME_MS)
        self.min_threshold = min_threshold
        self._noise_floor = min_threshold / 3
        self._pending = np.zeros(0, dtype=np.float32)  # samples not yet framed
        self._speech_run = 0  # consecutive speech frames
        self._silence_run = 0  # consecutive silent frames
        self._qualified = False  # enough speech since the last boundary
        self._new_speech = False  # speech the caller has not consumed yet
        self._boundary = False

    # -- public API -------------------------------------------------------

    @property
    def threshold(self) -> float:
        return max(self.min_threshold, self._noise_floor * 3.0)

    def push(self, samples: np.ndarray) -> None:
        """Feed 16 kHz mono float32 in [-1, 1]."""
        if len(samples) == 0:
            return
        self._pending = np.concatenate([self._pending, np.asarray(samples, dtype=np.float32)])
        while len(self._pending) >= FRAME_SAMPLES:
            frame = self._pending[:FRAME_SAMPLES]
            self._pending = self._pending[FRAME_SAMPLES:]
            self._on_frame(frame)

    def consume_speech(self) -> bool:
        """True if (qualified) speech arrived since the last call; clears the flag."""
        seen, self._new_speech = self._new_speech, False
        return seen

    def take_boundary(self) -> bool:
        """True exactly once after a speech run is followed by enough silence."""
        if self._boundary:
            self._boundary = False
            return True
        return False

    def reset(self) -> None:
        """Forget buffered audio and runs (pause / resume / after a flush)."""
        self._pending = np.zeros(0, dtype=np.float32)
        self._speech_run = self._silence_run = 0
        self._qualified = self._new_speech = self._boundary = False

    # -- internals --------------------------------------------------------

    def _on_frame(self, frame: np.ndarray) -> None:
        rms = float(np.sqrt(np.mean(frame * frame))) if len(frame) else 0.0
        if rms >= self.threshold:
            self._speech_run += 1
            self._silence_run = 0
            if self._speech_run >= self.min_speech_frames:
                self._qualified = True
                self._new_speech = True
            return
        # Slowly track the background level so a noisy room does not count as speech.
        self._noise_floor = 0.95 * self._noise_floor + 0.05 * rms
        self._speech_run = 0
        self._silence_run += 1
        if self._qualified and self._silence_run >= self.min_silence_frames:
            self._boundary = True
            self._qualified = False
            self._new_speech = False
            self._silence_run = 0
