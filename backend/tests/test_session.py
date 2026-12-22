"""Session behaviour: readiness gate, streaming partials/segments, translation coalescing."""

import asyncio
import contextlib

import numpy as np
import pytest

from app.config import Settings
from app.segmenter import SAMPLE_RATE
from app.session import ListeningSession
from app.streaming import Word
from app.stt.base import Transcript


class ScriptedSTT:
    """Scripted hypotheses: one per live pass and one per final pass (S2).

    ``finals`` is consumed by ``transcribe_final``; empty entries (or running
    out) mean "the second pass produced nothing", which must fall back to the
    first-pass text. ``metrics`` is merged into every live hypothesis, so a test
    can hand the session whisper's no-speech / logprob / compression signals.
    """

    name = "scripted"

    def __init__(self, hypotheses=None, language="en", finals=None, metrics=None):
        self._script = [[Word(text=t, start=s, end=e) for t, s, e in h] for h in (hypotheses or [])]
        self._finals = list(finals or [])
        self.metrics = dict(metrics or {})
        self.language = language
        self.passes = 0
        self.languages = []
        self.prompts = []
        self.final_calls = []

    def load(self):
        pass

    def transcribe_words(self, audio, *, language=None, initial_prompt=None):
        self.passes += 1
        self.languages.append(language)
        self.prompts.append(initial_prompt)
        words = self._script.pop(0) if self._script else []
        return Transcript(
            text=" ".join(w.text for w in words), language=self.language, words=list(words), **self.metrics
        )

    def transcribe_final(self, audio, *, language=None, initial_prompt=None):
        self.final_calls.append({"language": language, "prompt": initial_prompt, "samples": len(audio)})
        scripted = self._finals.pop(0) if self._finals else ""
        if isinstance(scripted, Transcript):
            return scripted
        return Transcript(text=scripted, language=language or self.language)


class FakeTranslator:
    name = "fake"

    def __init__(self, delay=0.0, *, complete_delay=0.0, complete_replies=None):
        self.delay = delay
        self.complete_delay = complete_delay
        self.complete_replies = list(complete_replies or [])
        self.calls = []
        self.complete_calls = []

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

    async def complete(self, prompt):
        self.complete_calls.append(prompt)
        if self.complete_delay:
            await asyncio.sleep(self.complete_delay)
        if self.complete_replies:
            return self.complete_replies.pop(0)
        return '{"is_question": true, "question": "Q?", "points": ["a", "b", "c"], "answer": "A"}'


def tone(seconds: float) -> bytes:
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (np.sin(2 * np.pi * 220 * t) * 0.3 * 32767).astype("<i2").tobytes()


async def until(predicate, timeout: float = 3.0) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.005)


def make_session(
    *,
    stt=None,
    translator=None,
    assist=None,
    stt_status=lambda: "ready",
    settings=None,
    profile="",
    answer_lang="es",
):
    sent = []

    async def send(msg):
        sent.append(msg)

    stt = stt if stt is not None else ScriptedSTT()
    tr = translator if translator is not None else FakeTranslator()
    session = ListeningSession(
        settings=settings if settings is not None else Settings(),
        stt=stt,
        translator=tr,
        assist=assist,
        send=send,
        stt_status=stt_status,
        profile=profile,
        answer_lang=answer_lang,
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
    session.handle_audio(tone(1.2))
    await until(lambda: stt.passes == 1)
    first = of_type(sent, "partial")[0]
    assert first["text"] == "Hola mundo." and first["stable"] == "" and first["id"] == 1
    assert of_type(sent, "segment") == []

    session.handle_audio(tone(1.2))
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
    session.handle_audio(tone(1.2))
    await until(lambda: stt.passes == 1)
    session.handle_audio(tone(1.2))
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
        session.handle_audio(tone(1.2))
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
    session.handle_audio(tone(1.2))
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
    session.handle_audio(tone(1.2))
    await until(lambda: stt.passes == 1)
    await session.stop()
    await session.close()
    assert [m["text"] for m in of_type(sent, "segment")] == ["one two"]
    assert [m["text"] for m in of_type(sent, "translation")] == ["tr:one two:es"]


async def test_play_pause_stop_state_sequence():
    stt = ScriptedSTT()
    session, sent, _ = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    session.handle_audio(tone(1.2))
    await session.handle_control({"type": "pause"})
    session.handle_audio(tone(1.2))  # ignored while paused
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
        session.handle_audio(tone(1.2))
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
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await session.handle_control({"type": "config", "targetLang": "en", "sourceLang": "es"})
    session.handle_audio(tone(1.2))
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
        session.handle_audio(tone(1.2))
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
    session.handle_audio(tone(1.2))
    await until(lambda: stt.passes == 1)
    await session.stop()
    await session.close()
    segments = of_type(sent, "segment")
    assert [segment["lang"] for segment in segments] == ["es"]
    assert [segment["text"] for segment in segments] == ["Hola"]


# ---- second pass: a closed line is re-transcribed as a whole (S2/S3) -------


async def test_the_final_pass_replaces_the_committed_line():
    stt = ScriptedSTT(
        [
            [("hola", 0.0, 0.3), ("mundo", 0.3, 0.6)],
            [("hola", 0.0, 0.3), ("mundo", 0.3, 0.6)],
        ],
        finals=["Hola, mundo."],
    )
    session, sent, _ = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    session.handle_audio(tone(1.2))
    await until(lambda: stt.passes == 1)
    session.handle_audio(tone(1.2))
    await until(lambda: stt.passes == 2)
    await session.stop()
    await session.close()

    # The line was "hola mundo" in the first pass; the second pass decides.
    assert [m["text"] for m in of_type(sent, "segment")] == ["Hola, mundo."]
    assert len(stt.final_calls) == 1
    call = stt.final_calls[0]
    assert call["language"] == "en"  # the line's language, not auto again
    assert call["prompt"] is None  # nothing committed before the first line
    # Its whole audio span (first word start to last word end, with padding).
    assert SAMPLE_RATE * 0.5 <= call["samples"] <= SAMPLE_RATE * 1.2


async def test_the_final_pass_gets_the_previous_final_text_as_prompt():
    stt = ScriptedSTT(
        [
            [("uno.", 0.0, 0.6)],
            [("uno.", 0.0, 0.6), ("dos.", 0.8, 1.4)],
            [("dos.", 0.0, 0.6)],
        ],
        language="es",
        finals=["Uno.", "Dos."],
    )
    session, sent, _ = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "en", "sourceLang": "auto"})
    for expected in (1, 2, 3):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(lambda: len(stt.final_calls) == 2)  # each line closed at its own period
    await session.stop()
    await session.close()

    assert [m["text"] for m in of_type(sent, "segment")] == ["Uno.", "Dos."]
    assert [call["prompt"] for call in stt.final_calls] == [None, "Uno."]
    assert [call["language"] for call in stt.final_calls] == ["es", "es"]


async def test_translation_receives_only_the_final_text():
    stt = ScriptedSTT(
        [
            [("hola", 0.0, 0.3)],
            [("hola", 0.0, 0.3), ("mundo.", 0.3, 0.6)],
            [("mundo.", 0.0, 0.3)],
        ],
        finals=["Hola, mundo."],
    )
    session, sent, tr = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2, 3):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(lambda: of_type(sent, "translation"))
    await session.stop()
    await session.close()

    assert [m["text"] for m in of_type(sent, "segment")] == ["Hola, mundo."]
    assert tr.calls == [("Hola, mundo.", "es", ())]  # no first-pass fragments


async def test_garbage_first_pass_is_replaced_by_the_final_pass():
    garbage = [("A", 0.0, 0.2), ("-S", 0.2, 0.3), ("-P", 0.3, 0.4)]
    stt = ScriptedSTT([garbage, garbage], finals=["And so my fellow Americans."])
    session, sent, tr = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await session.stop()
    await session.close()

    assert [m["text"] for m in of_type(sent, "segment")] == ["And so my fellow Americans."]
    assert tr.calls[0][0] == "And so my fellow Americans."


async def test_garbage_line_is_dropped_when_the_final_pass_does_not_confirm():
    garbage = [("A", 0.0, 0.2), ("-S", 0.2, 0.3), ("-P", 0.3, 0.4)]
    stt = ScriptedSTT([garbage, garbage], finals=[""])  # the second pass produced nothing
    session, sent, tr = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await session.stop()
    await session.close()

    assert of_type(sent, "segment") == []
    assert tr.calls == []


async def test_all_caps_first_pass_is_dropped_when_the_final_pass_is_empty():
    stt = ScriptedSTT([[("THANKS", 0.0, 0.3), ("FOR", 0.3, 0.5), ("WATCHING", 0.5, 0.9)]], finals=[""])
    session, sent, tr = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    session.handle_audio(tone(1.2))
    await session.stop()
    await session.close()

    assert of_type(sent, "segment") == []
    assert tr.calls == []


# ---- S4: no pass on too little new speech, no hallucinations ---------------


async def test_live_passes_wait_for_a_second_of_new_speech():
    stt = ScriptedSTT([[("hola", 0.0, 0.3)]])
    session, sent, _ = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    session.handle_audio(tone(0.9))
    await asyncio.sleep(0.1)
    assert stt.passes == 0
    assert of_type(sent, "partial") == []

    session.handle_audio(tone(1.0))  # 1.9 s of new speech in total
    await until(lambda: stt.passes == 1)
    await session.stop()
    await session.close()


async def test_a_pause_still_transcribes_a_short_window():
    # A flush is the last chance for that audio: dropping it would lose words.
    stt = ScriptedSTT([[("sí", 0.0, 0.3)]])
    session, sent, _ = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "es"})
    session.handle_audio(tone(0.5))
    await asyncio.sleep(0.1)
    assert stt.passes == 0  # too little for a live pass

    await session.handle_control({"type": "pause"})
    assert stt.passes == 1
    assert [m["text"] for m in of_type(sent, "segment")] == ["sí"]
    await session.close()


@pytest.mark.parametrize(
    "metrics",
    [
        {"no_speech_prob": 0.9, "avg_logprob": -1.0},  # whisper's own pair of signals
        {"avg_logprob": -1.7},  # very low confidence on its own
        {"compression_ratio": 3.0},  # repeated text
    ],
)
async def test_hallucinated_passes_are_not_committed(metrics):
    stt = ScriptedSTT([[("Thanks for watching!", 0.0, 0.4)], [("Thanks for watching!", 0.0, 0.4)]], metrics=metrics)
    session, sent, tr = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await session.stop()
    await session.close()

    assert stt.passes >= 2  # the passes did run
    assert of_type(sent, "partial") == []
    assert of_type(sent, "segment") == []
    assert tr.calls == []


async def test_a_line_longer_than_the_window_keeps_its_first_pass():
    settings = Settings(max_window_s=3.0)
    stt = ScriptedSTT(
        [
            [("alpha", 0.0, 0.3), ("beta", 0.3, 0.6)],
            [("alpha", 0.0, 0.3), ("beta", 0.3, 0.6), ("gamma", 2.0, 2.3)],
            [("gamma", 1.4, 1.7), ("delta", 2.6, 2.9)],
        ],
        finals=["alpha beta gamma delta"],
    )
    session, sent, _ = make_session(stt=stt, settings=settings)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2, 3):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    session.handle_audio(tone(1.2))  # still under the 3 s window
    session.handle_audio(tone(1.2))  # the window cap closes the line
    await until(lambda: of_type(sent, "segment"))
    await session.stop()
    await session.close()

    # The line is longer than one window: a second pass could only hear its tail and
    # would drop the beginning (R3-003), so the first-pass text stands.
    assert stt.final_calls == []
    assert [m["text"] for m in of_type(sent, "segment")] == ["alpha beta gamma delta"]


class FailingFinalSTT(ScriptedSTT):
    def transcribe_final(self, audio, *, language=None, initial_prompt=None):
        self.final_calls.append({"language": language, "prompt": initial_prompt, "samples": len(audio)})
        raise RuntimeError("CUDA error: out of memory")


async def test_a_failing_final_pass_keeps_the_first_pass_line_and_translates_it():
    """R3-002 / R4-final-pass-loss: a second-pass error never loses an agreed line."""
    stt = FailingFinalSTT(
        [
            [("hola", 0.0, 0.3)],
            [("hola", 0.0, 0.3), ("mundo.", 0.3, 0.6)],
            [("mundo.", 0.0, 0.3)],
        ],
    )
    session, sent, tr = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2, 3):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await session.stop()
    await session.close()

    assert stt.final_calls  # the second pass was attempted and failed
    assert [m["text"] for m in of_type(sent, "segment")] == ["hola mundo."]
    assert [c[0] for c in tr.calls] == ["hola mundo."]


async def test_lines_closed_together_do_not_share_audio():
    """R3-001: each closed line's final span stops at the next line's first word."""
    stt = ScriptedSTT(
        [
            [("uno.", 0.0, 0.6), ("dos.", 0.8, 1.4)],
            [("uno.", 0.0, 0.6), ("dos.", 0.8, 1.4)],
        ],
        language="es",
        finals=["Uno.", "Dos."],
    )
    session, sent, _ = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "en", "sourceLang": "es"})
    for expected in (1, 2):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(lambda: len(stt.final_calls) == 2)
    await session.stop()
    await session.close()

    first, second = stt.final_calls
    assert first["samples"] <= int(0.8 * SAMPLE_RATE)  # never past "dos." start
    assert second["samples"] >= int(0.6 * SAMPLE_RATE)  # "dos." keeps its own first word
    assert [m["text"] for m in of_type(sent, "segment")] == ["Uno.", "Dos."]


class FailingOnceFinalSTT(ScriptedSTT):
    def transcribe_final(self, audio, *, language=None, initial_prompt=None):
        if not self.final_calls:
            self.final_calls.append({"language": language, "prompt": initial_prompt, "samples": len(audio)})
            raise RuntimeError("transient CUDA error")
        return super().transcribe_final(audio, language=language, initial_prompt=initial_prompt)


async def test_a_kept_first_pass_still_becomes_context_for_the_next_line():
    """Validator regression: a first-pass fallback counts as heard text and prompt context."""
    stt = FailingOnceFinalSTT(
        [
            [("uno.", 0.0, 0.6)],
            [("uno.", 0.0, 0.6), ("dos.", 0.8, 1.4)],
            [("dos.", 0.0, 0.6)],
        ],
        language="es",
        finals=["Dos."],
    )
    session, sent, _ = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "en", "sourceLang": "auto"})
    for expected in (1, 2, 3):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(lambda: len(stt.final_calls) == 2)
    await session.stop()
    await session.close()

    assert [m["text"] for m in of_type(sent, "segment")] == ["uno.", "Dos."]
    assert stt.final_calls[1]["prompt"] == "uno."  # the kept line is the next line's context


# -- S7: provisional line, final pass off the live worker ---------------------


class GatedFinalSTT(ScriptedSTT):
    """The final pass waits on a gate, so a test can look at the session meanwhile."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        import threading

        self.gate = threading.Event()
        self.final_started = threading.Event()

    def transcribe_final(self, audio, *, language=None, initial_prompt=None):
        self.final_started.set()
        self.gate.wait(timeout=5)
        return super().transcribe_final(audio, language=language, initial_prompt=initial_prompt)


async def test_a_closed_line_shows_provisionally_before_its_final_pass():
    stt = GatedFinalSTT(
        [
            [("Hola", 0.0, 0.3), ("mundo.", 0.3, 0.6)],
            [("Hola", 0.0, 0.3), ("mundo.", 0.3, 0.6)],
        ],
        finals=["Hola, mundo."],
    )
    session, sent, tr = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(lambda: of_type(sent, "provisional"))
    await until(stt.final_started.is_set)
    provisional = of_type(sent, "provisional")[0]
    assert provisional == {"type": "provisional", "id": 1, "text": "Hola mundo.", "lang": "en", "start": 0.0, "end": 0.6}
    assert of_type(sent, "segment") == []  # the final pass is still running
    assert tr.calls == []  # S3: a provisional line is never translated

    stt.gate.set()
    await until(lambda: of_type(sent, "translation"))
    segment = of_type(sent, "segment")[0]
    assert segment["id"] == 1 and segment["text"] == "Hola, mundo."
    assert [call[0] for call in tr.calls] == ["Hola, mundo."]
    kinds = [m["type"] for m in sent if m["type"] in ("provisional", "segment", "translation")]
    assert kinds == ["provisional", "segment", "translation"]
    await session.stop()
    await session.close()


async def test_live_passes_keep_running_while_a_final_pass_is_busy():
    stt = GatedFinalSTT(
        [
            [("Uno", 0.0, 0.3), ("uno.", 0.3, 0.6)],
            [("Uno", 0.0, 0.3), ("uno.", 0.3, 0.6), ("dos", 1.5, 1.8)],
            [("dos", 0.9, 1.2), ("tres", 1.2, 1.5)],
        ],
        finals=["Uno, uno."],
    )
    session, sent, _ = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(stt.final_started.is_set)
    session.handle_audio(tone(1.2))
    await until(lambda: stt.passes == 3)  # not blocked behind the final pass
    await until(lambda: any(m.get("stable") == "dos" for m in of_type(sent, "partial")))
    assert of_type(sent, "segment") == []
    stt.gate.set()
    await session.stop()
    await session.close()


async def test_stop_reports_idle_only_after_pending_final_passes():
    stt = GatedFinalSTT(
        [[("Hola", 0.0, 0.3), ("mundo", 0.3, 0.6)]],
        finals=["Hola mundo."],
    )
    session, sent, tr = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    session.handle_audio(tone(1.2))
    await until(lambda: stt.passes == 1)
    stopping = asyncio.create_task(session.stop())
    await until(stt.final_started.is_set)
    await asyncio.sleep(0.05)
    assert session.state == "stopping"
    stt.gate.set()
    await stopping
    kinds = [m["type"] for m in sent if m["type"] in ("provisional", "segment", "translation", "state")]
    assert kinds[-4:] == ["provisional", "segment", "translation", "state"]
    assert sent[-1] == {"type": "state", "state": "idle"}
    assert [call[0] for call in tr.calls] == ["Hola mundo."]
    await session.close()


async def test_an_unconfirmed_garbage_line_is_neither_shown_nor_committed():
    # S4 + S7: the provisional uses the same filter as the fallback, so a line the
    # final pass rejects never reaches the client as a dangling provisional row.
    stt = ScriptedSTT(
        [[("NOT", 0.0, 0.3), ("WHAT", 0.3, 0.6), ("YOUR", 0.6, 0.9)]],
        finals=[""],
    )
    session, sent, tr = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    session.handle_audio(tone(1.2))
    await until(lambda: stt.passes == 1)
    await session.stop()
    assert of_type(sent, "provisional") == []
    assert of_type(sent, "segment") == []
    assert tr.calls == []
    await session.close()


async def test_close_with_queued_final_jobs_never_leaves_stop_hanging():
    stt = GatedFinalSTT(
        [[("Uno.", 0.0, 0.4), ("Dos.", 0.5, 0.9)],
         [("Uno.", 0.0, 0.4), ("Dos.", 0.5, 0.9)]],
        finals=["Uno.", "Dos."],
    )
    session, sent, _ = make_session(stt=stt)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(lambda: len(of_type(sent, "provisional")) == 2)
    await until(stt.final_started.is_set)
    stopping = asyncio.create_task(session.stop())
    await until(lambda: session.state == "stopping")
    await asyncio.wait_for(session.close(), 2.0)
    await asyncio.sleep(0.05)
    try:
        assert stopping.done(), "close() left stop() awaiting _final_q.join() forever"
    finally:
        if not stopping.done():
            stopping.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await stopping
    stt.gate.set()



# -- interview assist (S3/S4) -------------------------------------------------


async def test_a_question_produces_assist_with_points_answer_and_lang():
    stt = ScriptedSTT(
        [
            [("What", 0.0, 0.3), ("now?", 0.3, 0.6)],
            [("What", 0.0, 0.3), ("now?", 0.3, 0.6)],
        ]
    )
    reply = (
        "```json\n"
        '{"is_question": true, "question": "What now?", '
        '"points": ["one", "two", "three"], "answer": "Do the thing."}\n'
        "```"
    )
    tr = FakeTranslator(complete_replies=[reply])
    session, sent, _ = make_session(stt=stt, translator=tr, profile="Ingeniero con 10 años", answer_lang="en")
    await session.handle_control(
        {"type": "config", "targetLang": "es", "sourceLang": "en", "interview": True, "answerLang": "en"}
    )
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(lambda: of_type(sent, "assist"))
    await session.stop()
    await session.close()

    assert of_type(sent, "assist_pending") == [{"type": "assist_pending", "id": 1}]
    assist = of_type(sent, "assist")[0]
    assert assist == {
        "type": "assist",
        "id": 1,
        "question": "What now?",
        "points": ["one", "two", "three"],
        "answer": "Do the thing.",
        "lang": "en",
        "forced": False,
    }
    assert len(tr.complete_calls) == 1
    prompt = tr.complete_calls[0]
    assert "Ingeniero con 10 años" in prompt
    assert "What now?" in prompt
    assert "English" in prompt
    kinds = [m["type"] for m in sent]
    assert kinds.index("assist_pending") < kinds.index("assist")


async def test_a_non_question_produces_assist_skip():
    stt = ScriptedSTT(
        [
            [("I", 0.0, 0.2), ("see.", 0.2, 0.4)],
            [("I", 0.0, 0.2), ("see.", 0.2, 0.4)],
        ]
    )
    tr = FakeTranslator(complete_replies=['{"is_question": false, "question": "", "points": [], "answer": ""}'])
    session, sent, _ = make_session(stt=stt, translator=tr)
    await session.handle_control({"type": "config", "interview": True})
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(lambda: of_type(sent, "assist_skip"))
    await session.stop()
    await session.close()

    assert of_type(sent, "assist") == []
    assert of_type(sent, "assist_skip") == [{"type": "assist_skip", "id": 1}]
    assert len(tr.complete_calls) == 1


async def test_assist_coalesces_lines_that_arrive_during_a_slow_call():
    stt = ScriptedSTT(
        [
            [("Uno.", 0.0, 0.4)],
            [("Uno.", 0.0, 0.4), ("Dos.", 0.4, 0.8)],
            [("Dos.", 0.0, 0.4), ("Tres.", 0.4, 0.8)],
            [("Tres.", 0.0, 0.4)],
        ]
    )
    tr = FakeTranslator(
        complete_delay=0.4,
        complete_replies=[
            '{"is_question": true, "question": "Uno?", "points": ["a", "b", "c"], "answer": "A"}',
            '{"is_question": false, "question": "", "points": [], "answer": ""}',
        ],
    )
    session, sent, _ = make_session(stt=stt, translator=tr)
    await session.handle_control({"type": "config", "interview": True})
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2, 3, 4):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(lambda: len(of_type(sent, "segment")) == 3)
    await session.stop()
    await session.close()

    assert len(tr.complete_calls) == 2
    assert "Uno." in tr.complete_calls[0]
    assert "Dos." in tr.complete_calls[1] and "Tres." in tr.complete_calls[1]
    assert "Uno." in tr.complete_calls[1]  # the previous line is conversation context
    assert [m["id"] for m in of_type(sent, "assist")] == [1]
    assert [m["id"] for m in of_type(sent, "assist_skip")] == [2, 3]


async def test_forced_assist_works_even_when_not_a_question_and_unknown_id_errors():
    stt = ScriptedSTT(
        [
            [("Afirmación.", 0.0, 0.5)],
            [("Afirmación.", 0.0, 0.5)],
        ]
    )
    non_question = '{"is_question": false, "question": "", "points": [], "answer": ""}'
    forced_reply = (
        '{"is_question": false, "question": "Ayúdame", "points": ["p1", "p2", "p3"], "answer": "Respuesta"}'
    )
    tr = FakeTranslator(complete_replies=[non_question, forced_reply])
    session, sent, _ = make_session(stt=stt, translator=tr)
    await session.handle_control({"type": "config", "interview": True, "answerLang": "es"})
    await session.handle_control({"type": "start", "targetLang": "en", "sourceLang": "es"})
    for expected in (1, 2):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(lambda: of_type(sent, "assist_skip"))
    await session.handle_control({"type": "assist", "id": 1})
    await until(lambda: of_type(sent, "assist"))
    await session.handle_control({"type": "assist", "id": 999})
    await until(
        lambda: [m for m in of_type(sent, "error") if m.get("scope") == "assist" and m.get("id") == 999]
    )
    await session.stop()
    await session.close()

    assist = of_type(sent, "assist")[0]
    assert assist["id"] == 1 and assist["forced"] is True
    assert assist["question"] == "Ayúdame"
    assert assist["points"] == ["p1", "p2", "p3"]
    assert assist["answer"] == "Respuesta"
    assert assist["lang"] == "es"
    assert len(tr.complete_calls) == 2
    unknown = [m for m in of_type(sent, "error") if m.get("scope") == "assist" and m.get("id") == 999]
    assert len(unknown) == 1 and "999" in unknown[0]["message"]


async def test_invalid_assist_json_reports_one_error_and_keeps_running():
    stt = ScriptedSTT(
        [
            [("Hola.", 0.0, 0.4)],
            [("Hola.", 0.0, 0.4)],
        ]
    )
    tr = FakeTranslator(complete_replies=["not json at all"])
    session, sent, _ = make_session(stt=stt, translator=tr)
    await session.handle_control({"type": "config", "interview": True})
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(lambda: [m for m in of_type(sent, "error") if m.get("scope") == "assist"])
    await session.handle_control({"type": "ping"})
    await session.stop()
    await session.close()

    errors = [m for m in of_type(sent, "error") if m.get("scope") == "assist"]
    assert len(errors) == 1
    assert errors[0]["id"] == 1 and errors[0]["message"]
    assert of_type(sent, "assist") == [] and of_type(sent, "assist_skip") == []
    assert {"type": "pong"} in sent


async def test_interview_off_makes_no_assist_calls():
    stt = ScriptedSTT(
        [
            [("Pregunta?", 0.0, 0.5)],
            [("Pregunta?", 0.0, 0.5)],
        ]
    )
    tr = FakeTranslator()
    session, sent, _ = make_session(stt=stt, translator=tr)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(lambda: of_type(sent, "translation"))
    await session.stop()
    await session.close()

    assert tr.complete_calls == []
    assert of_type(sent, "assist_pending") == []
    assert of_type(sent, "assist") == []
    assert of_type(sent, "assist_skip") == []


async def test_translation_still_works_in_interview_mode():
    stt = ScriptedSTT(
        [
            [("Pregunta?", 0.0, 0.5)],
            [("Pregunta?", 0.0, 0.5)],
        ]
    )
    tr = FakeTranslator()
    session, sent, _ = make_session(stt=stt, translator=tr)
    await session.handle_control({"type": "config", "interview": True, "answerLang": "en"})
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(lambda: of_type(sent, "translation"))
    await until(lambda: of_type(sent, "assist"))
    await session.stop()
    await session.close()

    assert [m["text"] for m in of_type(sent, "translation")] == ["tr:Pregunta?:es"]
    assert [m["text"] for m in of_type(sent, "segment")] == ["Pregunta?"]
    assert len(tr.calls) == 1 and len(tr.complete_calls) == 1


async def test_config_echoes_interview_and_answer_lang():
    session, sent, _ = make_session()
    await session.handle_control(
        {"type": "config", "targetLang": "es", "sourceLang": "en", "interview": True, "answerLang": "en"}
    )
    assert sent[-1] == {
        "type": "config",
        "targetLang": "es",
        "sourceLang": "en",
        "interview": True,
        "answerLang": "en",
    }
    await session.close()


class GatedAssist(FakeTranslator):
    """A second engine whose completion blocks until the test releases it."""

    def __init__(self, reply=None):
        super().__init__(complete_replies=[reply] if reply is not None else [])
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def complete(self, prompt):
        self.complete_calls.append(prompt)
        self.started.set()
        await self.release.wait()
        if self.complete_replies:
            return self.complete_replies.pop(0)
        return '{"is_question": true, "question": "Q?", "points": ["a", "b", "c"], "answer": "A"}'


class SharedLockTranslator(FakeTranslator):
    """One lock shared by translate and complete, like the old single engine."""

    def __init__(self):
        super().__init__()
        self.lock = asyncio.Lock()

    async def translate(self, text, *, target_lang, source_lang, context, on_delta=None):
        async with self.lock:
            return await super().translate(
                text,
                target_lang=target_lang,
                source_lang=source_lang,
                context=context,
                on_delta=on_delta,
            )

    async def complete(self, prompt):
        async with self.lock:
            return await super().complete(prompt)


class FailingAssist(FakeTranslator):
    async def complete(self, prompt):
        self.complete_calls.append(prompt)
        raise RuntimeError("assist engine failed to start: boom")


async def test_assist_calls_go_to_the_second_engine_not_the_translator():
    stt = ScriptedSTT(
        [
            [("What", 0.0, 0.3), ("now?", 0.3, 0.6)],
            [("What", 0.0, 0.3), ("now?", 0.3, 0.6)],
        ]
    )
    reply = '{"is_question": true, "question": "What now?", "points": ["one", "two", "three"], "answer": "Do it."}'
    tr = FakeTranslator()
    assist = FakeTranslator(complete_replies=[reply])
    session, sent, _ = make_session(stt=stt, translator=tr, assist=assist)
    await session.handle_control({"type": "config", "interview": True, "answerLang": "en"})
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(lambda: of_type(sent, "assist"))
    await session.stop()
    await session.close()

    assert tr.complete_calls == []  # translation engine never receives assist prompts
    assert len(assist.complete_calls) == 1
    assert of_type(sent, "assist")[0]["question"] == "What now?"
    assert [m["text"] for m in of_type(sent, "translation")] == ["tr:What now?:es"]


async def test_slow_assist_does_not_delay_translation():
    stt = ScriptedSTT(
        [
            [("What", 0.0, 0.3), ("now?", 0.3, 0.6)],
            [("What", 0.0, 0.3), ("now?", 0.3, 0.6)],
        ]
    )
    tr = SharedLockTranslator()
    assist = GatedAssist()
    session, sent, _ = make_session(stt=stt, translator=tr, assist=assist)
    await session.handle_control({"type": "config", "interview": True})
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(assist.started.is_set)
    assert tr.complete_calls == []
    # The translation must arrive while the assist call is still blocked.
    await until(lambda: of_type(sent, "translation"))
    assert of_type(sent, "assist") == []
    assist.release.set()
    await until(lambda: of_type(sent, "assist"))
    await session.stop()
    await session.close()


async def test_assist_engine_failure_reports_scope_assist_and_translation_continues():
    stt = ScriptedSTT(
        [
            [("What", 0.0, 0.3), ("now?", 0.3, 0.6)],
            [("What", 0.0, 0.3), ("now?", 0.3, 0.6)],
        ]
    )
    tr = FakeTranslator()
    assist = FailingAssist()
    session, sent, _ = make_session(stt=stt, translator=tr, assist=assist)
    await session.handle_control({"type": "config", "interview": True})
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(lambda: [m for m in of_type(sent, "error") if m.get("scope") == "assist"])
    await until(lambda: of_type(sent, "translation"))
    await session.stop()
    await session.close()

    errors = [m for m in of_type(sent, "error") if m.get("scope") == "assist"]
    assert len(errors) == 1 and errors[0]["id"] == 1
    assert "assist engine failed to start: boom" in errors[0]["message"]
    assert [m["text"] for m in of_type(sent, "translation")] == ["tr:What now?:es"]
    assert tr.complete_calls == []


async def test_interview_off_never_calls_the_assist_engine():
    stt = ScriptedSTT(
        [
            [("Hola.", 0.0, 0.4)],
            [("Hola.", 0.0, 0.4)],
        ]
    )
    tr = FakeTranslator()
    assist = FakeTranslator()
    session, sent, _ = make_session(stt=stt, translator=tr, assist=assist)
    await session.handle_control({"type": "start", "targetLang": "es", "sourceLang": "en"})
    for expected in (1, 2):
        session.handle_audio(tone(1.2))
        await until(lambda: stt.passes == expected)
    await until(lambda: of_type(sent, "translation"))
    await session.stop()
    await session.close()

    assert assist.complete_calls == []
    assert tr.complete_calls == []
