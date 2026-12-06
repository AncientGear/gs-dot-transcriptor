"""Energy-based segmentation of a live PCM16 mono stream.

The browser streams 16 kHz mono PCM16 little-endian. We cut the stream into
utterances at pauses so each piece can be transcribed and translated while the
speaker keeps going. A segment ends when:

* speech was heard and is followed by ``min_silence_ms`` of silence, or
* it reaches ``max_segment_s`` (long monologues still flow), or
* the caller flushes it (pause / stop).

Segments with almost no speech are dropped; Whisper tends to hallucinate on
silence ("Thanks for watching!").
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

SAMPLE_RATE = 16_000
FRAME_MS = 30
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000
PREROLL_FRAMES = 5  # 150 ms kept before speech so the first syllable survives


@dataclass
class Segment:
    audio: np.ndarray  # float32 in [-1, 1]
    start_s: float  # offset since the stream started
    end_s: float


class Segmenter:
    def __init__(
        self,
        *,
        min_silence_ms: int = 600,
        max_segment_s: float = 12.0,
        min_speech_ms: int = 300,
        min_threshold: float = 0.008,
    ) -> None:
        self.min_silence_frames = max(1, min_silence_ms // FRAME_MS)
        self.max_frames = int(max_segment_s * 1000 // FRAME_MS)
        self.min_speech_frames = max(1, min_speech_ms // FRAME_MS)
        self.min_threshold = min_threshold
        self._noise_floor = min_threshold / 3
        self._pending = np.zeros(0, dtype=np.float32)  # samples not yet framed
        self._frames: list[np.ndarray] = []
        self._speech_frames = 0
        self._silence_run = 0
        self._consumed_frames = 0  # frames already emitted or discarded
        self._segment_start_frame = 0
        self._preroll: deque[np.ndarray] = deque(maxlen=PREROLL_FRAMES)

    # -- public API -------------------------------------------------------

    def push(self, pcm16: bytes) -> list[Segment]:
        """Feed raw PCM16LE bytes; return any segments that completed."""
        if len(pcm16) % 2:
            pcm16 = pcm16[:-1]
        samples = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0
        self._pending = np.concatenate([self._pending, samples])
        out: list[Segment] = []
        while len(self._pending) >= FRAME_SAMPLES:
            frame = self._pending[:FRAME_SAMPLES]
            self._pending = self._pending[FRAME_SAMPLES:]
            seg = self._on_frame(frame)
            if seg is not None:
                out.append(seg)
        return out

    def flush(self) -> Segment | None:
        """Close the current segment (pause/stop)."""
        if len(self._pending) and self._frames:
            self._frames.append(self._pending)
            self._pending = np.zeros(0, dtype=np.float32)
        return self._cut()

    def reset_clock(self) -> None:
        """Forget buffered audio, keep the timeline (used on resume)."""
        self._pending = np.zeros(0, dtype=np.float32)
        self._drop()

    # -- internals --------------------------------------------------------

    @property
    def threshold(self) -> float:
        return max(self.min_threshold, self._noise_floor * 3.0)

    def _on_frame(self, frame: np.ndarray) -> Segment | None:
        rms = float(np.sqrt(np.mean(frame * frame))) if len(frame) else 0.0
        is_speech = rms >= self.threshold
        if not is_speech:
            # Slowly track the background level so a noisy room does not count as speech.
            self._noise_floor = 0.95 * self._noise_floor + 0.05 * rms

        if not self._frames and not is_speech:
            # Idle: remember a short pre-roll so the first syllable is not clipped.
            self._preroll.append(frame)
            self._consumed_frames += 1
            return None

        if not self._frames:
            self._frames.extend(self._preroll)
            self._segment_start_frame = self._consumed_frames - len(self._preroll)
            self._preroll.clear()
        self._frames.append(frame)
        if is_speech:
            self._speech_frames += 1
            self._silence_run = 0
        else:
            self._silence_run += 1

        if self._silence_run >= self.min_silence_frames or len(self._frames) >= self.max_frames:
            return self._cut()
        return None

    def _cut(self) -> Segment | None:
        if not self._frames:
            return None
        speech = self._speech_frames
        n_frames = len(self._frames)
        start = self._segment_start_frame
        audio = np.concatenate(self._frames)
        self._consumed_frames = start + n_frames
        self._drop()
        if speech < self.min_speech_frames:
            return None
        return Segment(
            audio=audio,
            start_s=start * FRAME_MS / 1000,
            end_s=(start + n_frames) * FRAME_MS / 1000,
        )

    def _drop(self) -> None:
        self._preroll.clear()
        self._frames = []
        self._speech_frames = 0
        self._silence_run = 0
