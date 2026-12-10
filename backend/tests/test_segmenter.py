"""Energy voice-activity detection behind the streaming buffer.

The old segmenter cut utterances at pauses; streaming no longer cuts audio, but
it still needs to know when somebody is speaking and when a speech run ended,
so silence and pauses can flush the committed tail.
"""

import numpy as np
import pytest

from app.segmenter import SAMPLE_RATE, AudioHistory, EnergyVAD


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


# ---- audio history kept for the final pass (S2/S3) -------------------------


def test_audio_history_slices_by_absolute_time():
    history = AudioHistory(keep_s=5.0)
    history.push(tone(1.0))
    history.push(tone(1.0))
    assert history.start == pytest.approx(0.0)
    assert history.end == pytest.approx(2.0)
    chunk = history.slice(0.5, 1.5)
    assert len(chunk) == SAMPLE_RATE
    expected = np.concatenate([tone(1.0)[SAMPLE_RATE // 2 :], tone(1.0)[: SAMPLE_RATE // 2]])
    assert np.allclose(chunk, expected)
    # Out-of-range ends are clamped to what was heard, never padded.
    assert len(history.slice(0.0, 9.0)) == 2 * SAMPLE_RATE
    assert len(history.slice(-1.0, 0.25)) == SAMPLE_RATE // 4
    assert len(history.slice(5.0, 6.0)) == 0


def test_audio_history_forgets_whole_chunks_older_than_its_keep_window():
    history = AudioHistory(keep_s=2.0)
    for _ in range(5):
        history.push(tone(1.0))
    assert history.end == pytest.approx(5.0)
    # Whole chunks are dropped, so at least keep_s stays (never less).
    assert history.start == pytest.approx(2.0)
    assert len(history.slice(0.0, 5.0)) == 3 * SAMPLE_RATE
    assert len(history.slice(3.5, 5.0)) == SAMPLE_RATE * 3 // 2


def test_audio_history_forgets_everything_on_reset():
    history = AudioHistory(keep_s=2.0)
    history.push(tone(1.0))
    history.reset()
    assert history.start == 0.0 and history.end == 0.0
    assert len(history.slice(0.0, 1.0)) == 0


def test_speech_heard_after_the_last_pass_survives_the_boundary():
    # The flush that closes a line must not forget the tail it has to transcribe:
    # clearing the flag here is what truncated the last words of an utterance.
    vad = EnergyVAD(min_silence_ms=600, min_speech_ms=200)
    vad.push(tone(1.0))
    assert vad.consume_speech() is True  # a live pass already transcribed this
    vad.push(tone(0.4))  # more speech, nobody has transcribed it yet
    vad.push(silence(0.7))  # the run ends here
    assert vad.take_boundary() is True
    assert vad.consume_speech() is True

    # And a window whose speech was already transcribed reports no new speech.
    vad.push(silence(1.0))
    assert vad.consume_speech() is False


def test_short_dips_inside_speech_do_not_raise_the_threshold():
    # The adaptive floor used to learn from every loud dip between words, creep
    # over the speaker's own voice and deafen the detector for the rest of the
    # utterance (that silently truncated the last words of a clip).
    vad = EnergyVAD(min_silence_ms=600)
    quiet = vad.threshold
    for _ in range(20):
        vad.push(tone(0.3, amp=0.2))
        vad.push(tone(0.2, amp=0.03))
    assert vad.threshold == pytest.approx(quiet)
    vad.push(tone(0.4, amp=0.1))
    assert vad.consume_speech() is True


def test_a_real_pause_teaches_the_room_level():
    vad = EnergyVAD(min_silence_ms=600)
    vad.push(tone(1.0, amp=0.2))
    quiet = vad.threshold
    vad.push(noise(2.0))  # background during a real pause (> 600 ms)
    assert vad.threshold > quiet
