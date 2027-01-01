import asyncio
import os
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


async def test_lists_and_switches_models(translator):
    models = await translator.list_models()
    assert [f"{m['provider']}/{m['id']}" for m in models] == [
        "fake/alpha",
        "fake/beta",
        "claude-bridge/claude-haiku-5-5",
    ]
    assert all({"provider", "id", "name"} <= set(m) for m in models)

    current = await translator.current_model()
    assert (current["provider"], current["id"]) == ("fake", "alpha")

    chosen = await translator.set_model("fake", "beta")
    assert chosen["id"] == "beta"
    assert (await translator.current_model())["id"] == "beta"

    with pytest.raises(TranslationError, match="not available"):
        await translator.set_model("fake", "nope")
    assert (await translator.current_model())["id"] == "beta"


async def test_saved_model_is_applied_on_start_and_after_a_restart():
    t = PiRpcTranslator(command=FAKE, model="claude-bridge/claude-haiku-5-5")
    await t.start()
    try:
        assert (await t.current_model())["id"] == "claude-haiku-5-5"
        proc = t._proc
        proc.kill()  # sudden death: the next command must start a fresh engine
        await proc.wait()
        assert (await t.current_model())["id"] == "claude-haiku-5-5"
    finally:
        await t.close()


async def test_unavailable_saved_model_keeps_the_engine_default():
    t = PiRpcTranslator(command=FAKE, model="claude-bridge/missing")
    await t.start()
    try:
        current = await t.current_model()
        assert current["id"] == "alpha"
        assert "not available" in t.model_error
    finally:
        await t.close()


async def test_set_model_waits_for_a_running_translation(translator):
    slow = asyncio.create_task(translator.translate("SLOW", target_lang="en", source_lang=None, context=[]))
    await asyncio.sleep(0.2)
    switch = asyncio.create_task(translator.set_model("fake", "beta"))
    await asyncio.sleep(0.2)
    assert not switch.done()  # never interleaves with the prompt in flight

    slow.cancel()
    with pytest.raises(asyncio.CancelledError):
        await slow
    assert (await asyncio.wait_for(switch, 2))["id"] == "beta"


async def test_missing_command_is_a_clear_error():
    t = PiRpcTranslator(command=["definitely-not-a-real-binary-xyz"])
    with pytest.raises(TranslationError, match="not found"):
        await t.start()


async def test_generic_completion_uses_the_same_engine_without_breaking_translation(translator):
    out = await translator.complete("assist prompt")
    assert out == '{"is_question": true, "question": "Q?", "points": ["a", "b", "c"], "answer": "A"}'
    assert await translator.translate("hola", target_lang="en", source_lang="es", context=[]) == "HOLA"


async def test_loop_shutdown_with_a_running_unclosed_engine_does_not_hang():
    """asyncio.run cancels the engine reader at shutdown; it must not wait for a live child."""
    backend = Path(__file__).resolve().parents[1]
    script = (
        "import asyncio, sys\n"
        "from app.translate.pi_rpc import PiRpcTranslator\n"
        "async def main():\n"
        "    t = PiRpcTranslator(command=[sys.executable, sys.argv[1]])\n"
        "    await t.start()\n"
        "asyncio.run(main())\n"
    )
    env = {**os.environ, "PYTHONPATH": str(backend)}
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        script,
        str(Path(__file__).with_name("fake_pi.py")),
        cwd=backend,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=6)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        pytest.fail("asyncio shutdown hung waiting for a live engine at interpreter exit")
    assert proc.returncode == 0, err.decode("utf-8", "replace")


async def test_completion_can_outlast_the_translation_timeout(translator):
    translator._timeout_s = 0.0
    with pytest.raises(TranslationError, match="timed out"):
        await translator.complete("assist prompt")
    assert await translator.complete("assist prompt", timeout_s=5)
