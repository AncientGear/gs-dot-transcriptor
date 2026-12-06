import asyncio

import numpy as np

from app.config import Settings
from app.segmenter import SAMPLE_RATE
from app.session import ListeningSession
from app.stt.base import Transcript


class FakeSTT:
    name = "fake"

    def __init__(self):
        self.calls = 0

    def load(self):
        pass

    def transcribe(self, audio, language):
        self.calls += 1
        return Transcript(text=f"utterance {self.calls}", language=language or "en")


class FakeTranslator:
    name = "fake"

    def __init__(self):
        self.seen = []

    async def start(self):
        pass

    async def close(self):
        pass

    async def translate(self, text, *, target_lang, source_lang, context, on_delta=None):
        self.seen.append((text, target_lang, tuple(context)))
        if on_delta:
            await on_delta("tr:")
        return f"tr:{text}:{target_lang}"


def tone(seconds):
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (np.sin(2 * np.pi * 220 * t) * 0.3 * 32767).astype("<i2").tobytes()


def silence(seconds):
    return np.zeros(int(seconds * SAMPLE_RATE), dtype="<i2").tobytes()


async def make_session():
    sent = []

    async def send(msg):
        sent.append(msg)

    tr = FakeTranslator()
    session = ListeningSession(settings=Settings(), stt=FakeSTT(), translator=tr, send=send)
    return session, sent, tr


async def test_play_pause_stop_flow():
    session, sent, tr = await make_session()
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "auto"})
    session.handle_audio(tone(1.0) + silence(0.8))  # one complete utterance

    await session.handle_control({"type": "pause"})
    session.handle_audio(tone(1.0) + silence(0.8))  # ignored while paused

    await session.handle_control({"type": "resume"})
    session.handle_audio(tone(1.0))  # cut by stop's flush
    await session.stop()
    await session.close()

    states = [m["state"] for m in sent if m["type"] == "state"]
    assert states == ["listening", "paused", "listening", "stopping", "idle"]
    segments = [m for m in sent if m["type"] == "segment"]
    translations = [m for m in sent if m["type"] == "translation"]
    assert [s["text"] for s in segments] == ["utterance 1", "utterance 2"]
    assert [t["text"] for t in translations] == ["tr:utterance 1:es", "tr:utterance 2:es"]
    # the second translation got the first as context
    assert tr.seen[1][2] == ("utterance 1",)
    # every translation arrives after its segment
    order = [(m["type"], m.get("id")) for m in sent if m["type"] in ("segment", "translation")]
    assert order.index(("segment", 2)) < order.index(("translation", 2))


async def test_same_language_skips_model():
    session, sent, tr = await make_session()
    await session.handle_control({"type": "start", "targetLang": "en", "sourceLang": "en"})
    session.handle_audio(tone(1.0) + silence(0.8))
    await session.stop()
    await session.close()
    translation = next(m for m in sent if m["type"] == "translation")
    assert translation["skipped"] is True and translation["text"] == "utterance 1"
    assert tr.seen == []


async def test_target_language_change_applies_to_next_segment():
    session, sent, tr = await make_session()
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    session.handle_audio(tone(1.0) + silence(0.8))
    await asyncio.sleep(0.05)
    await session.handle_control({"type": "config", "targetLang": "en", "sourceLang": "es"})
    session.handle_audio(tone(1.0) + silence(0.8))
    await session.stop()
    await session.close()
    # first utterance: en -> es; after the switch: es -> en
    assert [t for _, t, _ in tr.seen] == ["es", "en"]
    assert [m["lang"] for m in sent if m["type"] == "segment"] == ["en", "es"]
