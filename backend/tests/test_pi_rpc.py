import sys
from pathlib import Path

import pytest

from app.translate.base import TranslationError
from app.translate.pi_rpc import PiRpcTranslator, build_prompt

FAKE = [sys.executable, str(Path(__file__).with_name("fake_pi.py"))]


@pytest.fixture
async def translator():
    t = PiRpcTranslator(command=FAKE, timeout_s=2, reset_every=2)
    await t.start()
    yield t
    await t.close()


def test_prompt_marks_context_and_target():
    prompt = build_prompt("hello", target_lang="es", source_lang="en", context=["before"])
    assert "Target language: Spanish." in prompt
    assert "<context>\nbefore\n</context>" in prompt
    assert prompt.endswith("<translate>\nhello\n</translate>")


async def test_streams_deltas_and_returns_text(translator):
    deltas = []

    async def on_delta(d):
        deltas.append(d)

    out = await translator.translate("hola mundo", target_lang="en", source_lang="es", context=[], on_delta=on_delta)
    assert out == "HOLA MUNDO"
    assert "".join(deltas) == "HOLA MUNDO" and len(deltas) == 2


async def test_resets_session_periodically(translator):
    for word in ("a", "b", "c"):
        assert await translator.translate(word, target_lang="en", source_lang=None, context=[]) == word.upper()
    assert translator._since_reset == 1  # reset_every=2: reset happened before the third


async def test_model_error_raises(translator):
    with pytest.raises(TranslationError, match="quota"):
        await translator.translate("FAIL", target_lang="en", source_lang=None, context=[])


async def test_timeout_aborts_and_recovers(translator):
    with pytest.raises(TranslationError, match="timed out"):
        await translator.translate("SLOW", target_lang="en", source_lang=None, context=[])
    assert await translator.translate("ok", target_lang="en", source_lang=None, context=[]) == "OK"


async def test_restarts_after_crash(translator):
    with pytest.raises(TranslationError):
        await translator.translate("CRASH", target_lang="en", source_lang=None, context=[])
    assert await translator.translate("back", target_lang="en", source_lang=None, context=[]) == "BACK"


async def test_missing_command_is_a_clear_error():
    t = PiRpcTranslator(command=["definitely-not-a-real-binary-xyz"])
    with pytest.raises(TranslationError, match="not found"):
        await t.start()
