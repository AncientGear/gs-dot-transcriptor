import numpy as np

from app.segmenter import SAMPLE_RATE, Segmenter


def tone(seconds: float, amp: float = 0.3) -> bytes:
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (np.sin(2 * np.pi * 220 * t) * amp * 32767).astype("<i2").tobytes()


def silence(seconds: float) -> bytes:
    return np.zeros(int(seconds * SAMPLE_RATE), dtype="<i2").tobytes()


def test_cuts_at_pause_and_keeps_timeline():
    seg = Segmenter(min_silence_ms=600, max_segment_s=12)
    out = seg.push(silence(1.0) + tone(1.5) + silence(0.8) + tone(1.0) + silence(0.8))
    assert len(out) == 2
    first, second = out
    # pre-roll starts the segment 150 ms before speech
    assert abs(first.start_s - 0.85) < 0.05
    assert first.end_s < second.start_s
    assert 1.5 < len(first.audio) / SAMPLE_RATE < 2.5


def test_silence_only_produces_nothing():
    seg = Segmenter()
    assert seg.push(silence(5)) == []
    assert seg.flush() is None


def test_long_speech_is_split_at_max_length():
    seg = Segmenter(max_segment_s=3)
    out = seg.push(tone(7.5))
    assert len(out) == 2
    assert all(abs(len(s.audio) / SAMPLE_RATE - 3) < 0.05 for s in out)
    tail = seg.flush()
    assert tail is not None and len(tail.audio) / SAMPLE_RATE > 1


def test_flush_on_pause_returns_partial_utterance():
    seg = Segmenter()
    assert seg.push(tone(0.9)) == []
    tail = seg.flush()
    assert tail is not None
    assert len(tail.audio) / SAMPLE_RATE > 0.8


def test_tiny_blip_is_dropped():
    seg = Segmenter()
    assert seg.push(tone(0.1) + silence(1.0)) == []


def test_chunked_feeding_matches_single_push():
    data = silence(0.5) + tone(1.2) + silence(1.0)
    whole = Segmenter().push(data)
    seg = Segmenter()
    chunked = []
    for i in range(0, len(data), 3200 + 1):  # odd chunk size crosses sample boundaries
        chunked += seg.push(data[i : i + 3201])
    assert len(whole) == len(chunked) == 1
    assert abs(len(whole[0].audio) - len(chunked[0].audio)) <= 1
