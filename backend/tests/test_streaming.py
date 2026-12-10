"""LocalAgreement streaming state: pure logic, no Whisper involved."""

import pytest

from app.streaming import (
    LineBuilder,
    LocalAgreement,
    Word,
    is_all_caps,
    is_loop,
    is_single_letter_run,
    pick_text,
    synth_words,
)


def word(text: str, start: float, end: float) -> Word:
    return Word(text=text, start=start, end=end)


def test_first_hypothesis_is_all_partial():
    la = LocalAgreement()
    la.add_audio(2.0)
    update = la.update([word("hello", 0.0, 0.4), word("world", 0.4, 0.9)], language="en")
    assert update.committed == []
    assert update.partial == "hello world"
    assert la.window_start == 0.0
    assert la.language == "en"


def test_agreement_between_two_hypotheses_commits_the_common_prefix():
    la = LocalAgreement()
    la.add_audio(2.0)
    la.update([word("hello", 0.0, 0.4), word("world", 0.4, 0.9)])
    la.add_audio(0.6)
    update = la.update([word("hello", 0.0, 0.4), word("world", 0.4, 0.9), word("foo", 0.9, 1.4)])
    assert [w.text for w in update.committed] == ["hello", "world"]
    assert [round(w.start, 3) for w in update.committed] == [0.0, 0.4]
    assert update.partial == "foo"
    # the buffer is trimmed: the window now starts where the last committed word ended
    assert la.window_start == pytest.approx(0.9)
    assert la.window_s() == pytest.approx(2.6 - 0.9)


def test_changed_words_stay_partial():
    la = LocalAgreement()
    la.add_audio(1.0)
    la.update([word("hello", 0.0, 0.4), word("world", 0.4, 0.9)])
    update = la.update([word("hello", 0.0, 0.4), word("warm", 0.4, 0.9)])
    assert [w.text for w in update.committed] == ["hello"]
    assert update.partial == "warm"


def test_committed_words_get_absolute_times_across_trims():
    la = LocalAgreement()
    la.add_audio(3.0)
    first = la.update([word("one", 0.0, 0.5), word("two", 0.5, 1.0)], force=True)
    assert [round(w.start, 3) for w in first.committed] == [0.0, 0.5]
    assert la.window_start == pytest.approx(1.0)
    la.add_audio(1.0)
    second = la.update([word("three", 0.2, 0.7)], force=True)
    assert second.committed[0].start == pytest.approx(1.2)
    assert second.committed[0].end == pytest.approx(1.7)
    assert la.window_start == pytest.approx(1.7)


def test_flush_commits_what_the_last_hypothesis_left():
    la = LocalAgreement()
    la.add_audio(1.0)
    la.update([word("hola", 0.0, 0.4), word("mundo", 0.4, 0.9)])
    assert [w.text for w in la.flush()] == ["hola", "mundo"]
    assert la.window_start == pytest.approx(0.9)
    assert la.language is None  # language detection restarts per utterance
    assert la.flush() == []


def test_empty_hypothesis_keeps_the_pending_tail_for_the_flush():
    la = LocalAgreement()
    la.add_audio(1.0)
    la.update([word("hola", 0.0, 0.4)])
    update = la.update([])
    assert update.committed == []
    assert update.partial == "hola"
    assert [w.text for w in la.flush()] == ["hola"]


def test_window_grows_until_it_must_be_force_committed():
    la = LocalAgreement(max_window_s=5.0)
    la.add_audio(4.0)
    assert la.should_force() is False
    la.add_audio(1.5)
    assert la.should_force() is True
    update = la.update([word("long", 0.0, 0.4), word("speech", 0.4, 2.0)], force=True)
    assert [w.text for w in update.committed] == ["long", "speech"]
    assert update.partial == ""
    assert la.should_force() is False


def test_prompt_carries_committed_text_as_context():
    la = LocalAgreement()
    la.add_audio(1.0)
    la.update([word("the", 0.0, 0.2), word("quick", 0.2, 0.4), word("fox", 0.4, 0.6)], force=True)
    assert la.prompt() == "the quick fox"


def test_blank_words_are_ignored():
    la = LocalAgreement()
    la.add_audio(1.0)
    update = la.update([word("   ", 0.0, 0.1), word("ok", 0.1, 0.3)])
    assert update.partial == "ok"


def test_punctuation_changes_do_not_break_agreement():
    # Whisper repunctuates the same words as the window grows; that alone used
    # to block commits, so lines were confirmed late (and lag grew with them).
    la = LocalAgreement()
    la.add_audio(2.0)
    la.update([word("And", 0.0, 0.2), word("so", 0.2, 0.4), word("Americans,", 0.4, 0.9)])
    la.add_audio(0.6)
    update = la.update(
        [word("And", 0.0, 0.2), word("so", 0.2, 0.4), word("Americans!", 0.4, 0.9), word("ask", 0.9, 1.2)]
    )
    assert [w.text for w in update.committed] == ["And", "so", "Americans!"]
    assert update.partial == "ask"


def test_case_and_spacing_do_not_break_agreement():
    la = LocalAgreement()
    la.add_audio(1.0)
    la.update([word("Hello", 0.0, 0.4)])
    update = la.update([word(" hello ", 0.0, 0.4)])
    assert [w.text for w in update.committed] == ["hello"]


def test_synth_words_spreads_text_over_the_window():
    words = synth_words("one two three", 3.0)
    assert [w.text for w in words] == ["one", "two", "three"]
    assert words[0].start == 0.0
    assert words[-1].end == pytest.approx(3.0, abs=0.01)
    assert synth_words("", 1.0) == []


def test_line_builder_cuts_at_punctuation():
    lines = LineBuilder()
    assert lines.id == 1
    out = lines.add([word("Hola", 0.0, 0.3), word("mundo.", 0.3, 0.6)], lang="es")
    assert [(line.id, line.text) for line in out] == [(1, "Hola mundo.")]
    assert lines.id == 2 and lines.text == ""

    out = lines.add([word("¿Qué", 0.6, 0.9), word("tal?", 0.9, 1.2), word("Bien", 1.2, 1.5)], lang="es")
    assert [line.text for line in out] == ["¿Qué tal?"]
    assert lines.text == "Bien"

    tail = lines.take(lang="es")
    assert tail is not None and tail.text == "Bien" and tail.id == 3
    assert lines.take(lang="es") is None


def test_line_builder_caps_a_line_that_never_punctuates():
    lines = LineBuilder(max_words=3)
    out = lines.add([word(f"w{i}", i * 0.2, i * 0.2 + 0.2) for i in range(7)], lang="en")
    assert [len(line.text.split()) for line in out] == [3, 3]
    assert lines.text == "w6"


def test_line_builder_reset_keeps_ids_monotonic():
    lines = LineBuilder()
    lines.add([word("one.", 0.0, 0.3)], lang="en")
    assert lines.id == 2
    lines.reset()
    assert lines.text == "" and lines.id == 2


# ---- second pass: which text wins (S2/S3) and what is garbage (S4) --------


def test_single_letter_runs_are_garbage():
    # The observed hallucination: "A -S -P -L -A -T -Y" after a real sentence.
    assert is_single_letter_run("NOT WHAT YOUR COUNTRY CAN DO FOR YOU! A -S -P -L -A -T -Y") is True
    assert is_single_letter_run("A -S -P -L") is True
    assert is_single_letter_run("Hola, ¿qué tal?") is False
    # Scattered one-letter words are real language; only a run is garbage.
    assert is_single_letter_run("Dijo: a ver, y a ti") is False
    assert is_single_letter_run("") is False


def test_all_caps_lines_are_recognisable():
    assert is_all_caps("AND SO MY FELLOW AMERICANS") is True
    assert is_all_caps("THANKS FOR WATCHING!") is True
    assert is_all_caps("And so my fellow Americans") is False
    assert is_all_caps("SÍ.") is False  # too short to judge


def test_repetition_loops_are_garbage():
    assert is_loop("ORA ORA ORA ORA ORA ORA ORA ORA ORA") is True
    assert is_loop("Dice que no me carga. Dice que no me carga. Dice que no me carga.") is True
    assert is_loop("Hola buenas a ver tengo un problema con vuestra aplicación") is False
    assert is_loop("Vale, vale, muchas gracias.") is False  # real insistence, not a loop
    assert is_loop("") is False


def test_the_final_pass_replaces_the_first_pass_text():
    assert pick_text(final="Hola, mundo.", first="hola mundo") == "Hola, mundo."


def test_the_first_pass_is_the_fallback_when_the_final_pass_is_empty():
    assert pick_text(final="", first="Hola mundo") == "Hola mundo"
    assert pick_text(final=None, first="Hola mundo") == "Hola mundo"


def test_all_caps_first_pass_is_dropped_when_the_final_pass_does_not_confirm():
    assert pick_text(final="", first="THANKS FOR WATCHING") == ""
    # Confirmed: the final pass produced real text and wins anyway.
    assert pick_text(final="And so my fellow Americans", first="AND SO MY FELLOW AMERICANS") == (
        "And so my fellow Americans"
    )


def test_single_letter_garbage_is_dropped_even_when_it_is_the_only_text():
    assert pick_text(final=None, first="A -S -P -L") == ""
    assert pick_text(final="A -S -P -L", first="hola mundo") == "hola mundo"


def test_a_looping_final_pass_falls_back_to_the_first_pass():
    assert pick_text(final="ORA ORA ORA ORA", first="la aplicación no carga") == "la aplicación no carga"
    assert pick_text(final="ORA ORA ORA ORA", first="ORA ORA ORA ORA") == ""
