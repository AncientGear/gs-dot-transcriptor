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

from collections import deque

import numpy as np

SAMPLE_RATE = 16_000
FRAME_MS = 30
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000


class AudioHistory:
    """The last few seconds of audio, sliced by absolute time.

    The streaming buffer only keeps what the next live pass needs (it is
    trimmed to the last committed word), but a closed line has to be
    re-transcribed from its own first word (S2), which may be older than that.
    This keeps a slightly longer tail so a whole line can be cut out of it in
    one piece, then forgets it again.
    """

    def __init__(self, *, keep_s: float = 17.0) -> None:
        self.keep_s = keep_s
        self._chunks: deque[tuple[float, np.ndarray]] = deque()  # (absolute start, samples)
        self.end = 0.0  # absolute time right after the last sample pushed

    @property
    def start(self) -> float:
        return self._chunks[0][0] if self._chunks else self.end

    def push(self, samples: np.ndarray) -> None:
        if len(samples) == 0:
            return
        self._chunks.append((self.end, np.asarray(samples, dtype=np.float32)))
        self.end += len(samples) / SAMPLE_RATE
        # Forget whole chunks only: a half-dropped chunk would need copying on
        # every frame, and the caller clamps to what is still here anyway.
        while len(self._chunks) > 1:
            chunk_start, chunk = self._chunks[0]
            if chunk_start + len(chunk) / SAMPLE_RATE >= self.end - self.keep_s:
                break
            self._chunks.popleft()

    def slice(self, start: float, end: float) -> np.ndarray:
        """Samples heard in ``[start, end)``, clamped to what is still kept."""
        if end <= start:
            return np.zeros(0, dtype=np.float32)
        parts: list[np.ndarray] = []
        for chunk_start, chunk in self._chunks:
            chunk_end = chunk_start + len(chunk) / SAMPLE_RATE
            if chunk_end <= start or chunk_start >= end:
                continue
            first = max(0, int(round((start - chunk_start) * SAMPLE_RATE)))
            last = min(len(chunk), int(round((end - chunk_start) * SAMPLE_RATE)))
            if last > first:
                parts.append(chunk[first:last])
        if not parts:
            return np.zeros(0, dtype=np.float32)
        return parts[0] if len(parts) == 1 else np.concatenate(parts)

    def reset(self) -> None:
        self._chunks.clear()
        self.end = 0.0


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

    def diagnostics(self) -> dict:
        return {
            "threshold": round(self.threshold, 4),
            "floor": round(self._noise_floor, 4),
            "qualified": self._qualified,
            "new_speech": self._new_speech,
            "speech_run": self._speech_run,
            "pending": len(self._pending),
        }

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
        self._speech_run = 0
        self._silence_run += 1
        if self._silence_run >= self.min_silence_frames:
            # Only a real pause teaches the background level: a dip between two
            # words would otherwise creep the threshold up over the speaker's own
            # voice and the rest of the utterance would never be heard again.
            # One loud transient (a door, a click) also moves it only a little.
            level = min(rms, self._noise_floor * 4.0)
            self._noise_floor = 0.95 * self._noise_floor + 0.05 * level
        if self._qualified and self._silence_run >= self.min_silence_frames:
            self._boundary = True
            self._qualified = False
            # ``_new_speech`` is NOT cleared here: the flush this boundary triggers
            # still has to transcribe the speech heard since the last pass.
