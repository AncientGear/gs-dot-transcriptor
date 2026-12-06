"""Session behaviour: readiness gate, streaming partials/segments, translation coalescing."""

import asyncio

import numpy as np

from app.config import Settings
from app.segmenter import SAMPLE_RATE
from app.session import ListeningSession
from app.streaming import Word
from app.stt.base import Transcript


class ScriptedSTT:
    """Hands out one scripted hypothesis per pass; empty once the script runs out."""

    name = "scripted"

    def __init__(self, hypotheses=None, language="en"):
        self._script = [[Word(text=t, start=s, end=e) for t, s, e in h] for h in (hypotheses or [])]
        self.language = language
        self.passes = 0
        self.languages = []
        self.prompts = []

    def load(self):
        pass

    def transcribe_words(self, audio, *, language=None, initial_prompt=None):
        self.passes += 1
        self.languages.append(language)
        self.prompts.append(initial_prompt)
        words = self._script.pop(0) if self._script else []
        return Transcript(text=" ".join(w.text for w in words), language=self.language, words=list(words))


class FakeTranslator:
    name = "fake"

    def __init__(self, delay=0.0):
        self.delay = delay
        self.calls = []

    async def start(self):
        pass

    async def close(self):
        pass

    async def translate(self, text, *, target_lang, source_lang, context, on_delta=None):
        self.calls.append((text, target_lang, tuple(context)))
        if self.delay:
            await asyncio.sleep(self.delay)
        if on_delta:
            await on_delta("tr:")
        return f"tr:{text}:{target_lang}"


def tone(seconds: float) -> bytes:
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (np.sin(2 * np.pi * 220 * t) * 0.3 * 32767).astype("<i2").tobytes()


async def until(predicate, timeout: float = 3.0) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.005)


def make_session(*, stt=None, translator=None, stt_status=lambda: "ready"):
    sent = []

    async def send(msg):
        sent.append(msg)

    stt = stt if stt is not None else ScriptedSTT()
    tr = translator if translator is not None else FakeTranslator()
    session = ListeningSession(
        settings=Settings(),
        stt=stt,
        translator=tr,
        send=send,
        stt_status=stt_status,
    )
    return session, sent, tr


def of_type(sent, kind):
    return [m for m in sent if m["type"] == kind]


async def test_start_is_refused_while_the_model_is_loading():
    status = "loading"
    stt = ScriptedSTT([[("Hola.", 0.0, 0.4)]])
    session, sent, _ = make_session(stt=stt, stt_status=lambda: status)
    await session.handle_control({"type": "start", "targetLang": "es"})
    assert session.state == "idle"
    assert of_type(sent, "state") == []
    error = sent[-1]
    assert error["type"] == "error" and error["scope"] == "stt"
    assert error["code"] == "not_ready"
    assert error["message"] == "modelo cargando…"
    # audio is not queued behind the model: nothing gets transcribed
    session.handle_audio(tone(1.0))
    await asyncio.sleep(0.05)
    assert stt.passes == 0
    await session.close()


async def test_start_works_once_the_model_is_ready():
    status = "loading"
    session, sent, _ = make_session(stt_status=lambda: status)
    await session.handle_control({"type": "start", "targetLang": "es"})
    assert session.state == "idle"
    status = "ready"
    await session.handle_control({"type": "start", "targetLang": "es"})
    assert session.state == "listening"
    assert sent[-1] == {"type": "state", "state": "listening"}
    await session.close()


async def test_broken_model_reports_a_clear_error():
    session, sent, _ = make_session(stt_status=lambda: "error")
    await session.handle_control({"type": "start", "targetLang": "es"})
    assert session.state == "idle"
    assert sent[-1]["code"] == "stt_error"
    await session.close()


async def test_partial_streams_before_the_segment_is_committed():
    stt = ScriptedSTT(
        [
            [("Hola", 0.0, 0.3), ("mundo.", 0.3, 0.6)],
            [("Hola", 0.0, 0.3), ("mundo.", 0.3, 0.6)],
        ]
    )
    session, sent, _ = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    session.handle_audio(tone(0.7))
    await until(lambda: stt.passes == 1)
    first = of_type(sent, "partial")[0]
    assert first["text"] == "Hola mundo." and first["stable"] == "" and first["id"] == 1
    assert of_type(sent, "segment") == []

    session.handle_audio(tone(0.7))
    await until(lambda: of_type(sent, "segment"))
    kinds = [m["type"] for m in sent if m["type"] in ("partial", "segment")]
    assert kinds.index("partial") < kinds.index("segment")
    segment = of_type(sent, "segment")[0]
    assert segment["text"] == "Hola mundo."
    assert segment["id"] == 1 and segment["lang"] == "en"
    await session.stop()
    await session.close()


async def test_partial_carries_the_stable_prefix_of_the_open_line():
    stt = ScriptedSTT(
        [
            [("one", 0.0, 0.3), ("two", 0.3, 0.6)],
            [("one", 0.0, 0.3), ("two", 0.3, 0.6), ("three", 0.6, 0.9)],
        ]
    )
    session, sent, _ = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    session.handle_audio(tone(0.7))
    await until(lambda: stt.passes == 1)
    session.handle_audio(tone(0.7))
    await until(lambda: stt.passes == 2)
    await until(lambda: any(m.get("stable") == "one two" for m in of_type(sent, "partial")))
    last = of_type(sent, "partial")[-1]
    assert last["stable"] == "one two" and last["text"] == "three"
    assert of_type(sent, "segment") == []  # no punctuation yet: the line stays open
    await session.stop()
    await session.close()


async def test_lines_committed_during_a_slow_translation_are_coalesced():
    stt = ScriptedSTT(
        [
            [("Uno.", 0.0, 0.4)],
            [("Uno.", 0.0, 0.4), ("Dos.", 0.4, 0.8)],
            [("Dos.", 0.0, 0.4), ("Tres.", 0.4, 0.8)],
            [("Tres.", 0.0, 0.4)],
        ]
    )
    tr = FakeTranslator(delay=0.3)
    session, sent, _ = make_session(stt=stt, translator=tr)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2, 3, 4):
        session.handle_audio(tone(0.7))
        await until(lambda: stt.passes == expected)
    await until(lambda: len(of_type(sent, "segment")) == 3)
    await session.stop()
    await session.close()

    assert [m["text"] for m in of_type(sent, "segment")] == ["Uno.", "Dos.", "Tres."]
    # exactly one follow-up request carrying every line that waited, no backlog
    assert [call[0] for call in tr.calls] == ["Uno.", "Dos. Tres."]
    translations = of_type(sent, "translation")
    assert [(m["ids"], m["text"]) for m in translations] == [
        ([1], "tr:Uno.:es"),
        ([2, 3], "tr:Dos. Tres.:es"),
    ]
    # the streaming deltas are keyed by the whole group, so the UI can render them
    assert of_type(sent, "translation_delta")[-1]["ids"] == [2, 3]


async def test_pause_flushes_the_uncommitted_tail():
    stt = ScriptedSTT([[("Hola", 0.0, 0.4), ("mundo", 0.4, 0.9)]])
    session, sent, _ = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    session.handle_audio(tone(0.7))
    await until(lambda: stt.passes == 1)
    assert [m["text"] for m in of_type(sent, "partial")] == ["Hola mundo"]
    await session.handle_control({"type": "pause"})
    assert session.state == "paused"
    assert [m["text"] for m in of_type(sent, "segment")] == ["Hola mundo"]
    await session.close()


async def test_stop_flushes_the_uncommitted_tail():
    stt = ScriptedSTT([[("one", 0.0, 0.4), ("two", 0.4, 0.9)]])
    session, sent, _ = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    session.handle_audio(tone(0.7))
    await until(lambda: stt.passes == 1)
    await session.stop()
    await session.close()
    assert [m["text"] for m in of_type(sent, "segment")] == ["one two"]
    assert [m["text"] for m in of_type(sent, "translation")] == ["tr:one two:es"]


async def test_play_pause_stop_state_sequence():
    stt = ScriptedSTT()
    session, sent, _ = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    session.handle_audio(tone(0.7))
    await session.handle_control({"type": "pause"})
    session.handle_audio(tone(0.7))  # ignored while paused
    await session.handle_control({"type": "resume"})
    session.handle_audio(tone(0.5))
    await session.stop()
    await session.close()
    assert [m["state"] for m in of_type(sent, "state")] == [
        "listening",
        "paused",
        "listening",
        "stopping",
        "idle",
    ]


async def test_same_language_skips_the_model():
    stt = ScriptedSTT([[("hello.", 0.0, 0.5)], [("hello.", 0.0, 0.5)]])
    session, sent, tr = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "en", "sourceLang": "en"})
    for expected in (1, 2):
        session.handle_audio(tone(0.7))
        await until(lambda: stt.passes == expected)
    await until(lambda: of_type(sent, "translation"))
    await session.stop()
    await session.close()
    translation = of_type(sent, "translation")[0]
    assert translation["skipped"] is True
    assert translation["text"] == "hello." and translation["ids"] == [1]
    assert tr.calls == []


async def test_target_language_change_applies_to_the_next_line():
    stt = ScriptedSTT(
        [
            [("Hola.", 0.0, 0.4)],
            [("Hola.", 0.0, 0.4), ("Mundo.", 0.4, 0.8)],
            [("Mundo.", 0.0, 0.4)],
        ]
    )
    session, sent, tr = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2):
        session.handle_audio(tone(0.7))
        await until(lambda: stt.passes == expected)
    await session.handle_control({"type": "config", "targetLang": "en", "sourceLang": "es"})
    session.handle_audio(tone(0.7))
    await until(lambda: stt.passes == 3)
    await until(lambda: len(of_type(sent, "translation")) == 2)
    await session.stop()
    await session.close()
    assert [call[1] for call in tr.calls] == ["es", "en"]
    # the second line is translated with the first one as context
    assert tr.calls[1][2] == ("Hola.",)
    assert [m["lang"] for m in of_type(sent, "segment")] == ["en", "es"]


async def test_auto_detection_is_sticky_and_source_language_wins():
    stt = ScriptedSTT(
        [
            [("Hola", 0.0, 0.4)],
            [("Hola", 0.0, 0.4), ("mundo", 0.4, 0.8)],
            [("mundo", 0.0, 0.4)],
        ],
        language="es",
    )
    session, sent, _ = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "en", "sourceLang": "auto"})
    for expected in (1, 2, 3):
        session.handle_audio(tone(0.7))
        await until(lambda: stt.passes == expected)
    await session.stop()
    await session.close()
    # only the first pass asks the model to detect; the utterance keeps that language
    assert stt.languages == [None, "es", "es"]
    assert of_type(sent, "partial")[-1]["lang"] == "es"


async def test_flushed_line_keeps_the_detected_language():
    # A line closed by the same pass that flushed it must keep the language the
    # model detected, not fall back to "auto" because detection was reset.
    stt = ScriptedSTT([[("Hola", 0.0, 0.4)]], language="es")
    session, sent, _ = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "en", "sourceLang": "auto"})
    session.handle_audio(tone(0.7))
    await until(lambda: stt.passes == 1)
    await session.stop()
    await session.close()
    segments = of_type(sent, "segment")
    assert [segment["lang"] for segment in segments] == ["es"]
    assert [segment["text"] for segment in segments] == ["Hola"]
