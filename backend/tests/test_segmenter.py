"""Energy voice-activity detection behind the streaming buffer.

The old segmenter cut utterances at pauses; streaming no longer cuts audio, but
it still needs to know when somebody is speaking and when a speech run ended,
so silence and pauses can flush the committed tail.
"""

import numpy as np

from app.segmenter import SAMPLE_RATE, EnergyVAD


def tone(seconds: float, amp: float = 0.3) -> np.ndarray:
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (np.sin(2 * np.pi * 220 * t) * amp).astype(np.float32)


def noise(seconds: float, amp: float = 0.005) -> np.ndarray:
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (np.sin(2 * np.pi * 97 * t) * amp).astype(np.float32)


def silence(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * SAMPLE_RATE), dtype=np.float32)


def test_speech_is_detected_and_silence_closes_the_run():
    vad = EnergyVAD(min_silence_ms=600, min_speech_ms=200)
    vad.push(tone(1.0))
    assert vad.consume_speech() is True
    vad.push(silence(0.3))
    assert vad.take_boundary() is False
    vad.push(silence(0.4))  # 0.7 s of silence in total
    assert vad.take_boundary() is True
    assert vad.take_boundary() is False


def test_silence_alone_never_triggers_a_boundary():
    vad = EnergyVAD()
    vad.push(silence(5.0))
    assert vad.consume_speech() is False
    assert vad.take_boundary() is False


def test_short_blip_is_not_speech():
    vad = EnergyVAD(min_speech_ms=200)
    vad.push(tone(0.1))  # 100 ms
    assert vad.consume_speech() is False


def test_noise_floor_rises_in_a_noisy_room():
    vad = EnergyVAD(min_threshold=0.008)
    vad.push(silence(1.0))
    quiet = vad.threshold
    vad.push(noise(3.0))  # rms ~0.0035: below the threshold, so it raises the floor
    assert vad.threshold > quiet


def test_chunked_frames_give_the_same_verdict():
    data = tone(1.0)
    whole = EnergyVAD()
    whole.push(data)
    chunked = EnergyVAD()
    for i in range(0, len(data), 333):  # odd chunk sizes cross frame boundaries
        chunked.push(data[i : i + 333])
    assert chunked.consume_speech() is True
    assert whole.consume_speech() is True


def test_reset_forgets_everything_but_the_threshold():
    vad = EnergyVAD()
    vad.push(np.concatenate([tone(1.0), silence(1.0)]))
    assert vad.take_boundary() is True
    vad.reset()
    assert vad.take_boundary() is False
    assert vad.consume_speech() is False
