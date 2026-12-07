"""Engine home selection (S3): host mode keeps today's behaviour, private mode uses GS_DOT_ENGINE_HOME."""

import json
import os
import stat

import pytest

from app.config import Settings
from app.engine_home import (
    AGENT_DIR_ENV,
    MODE_HOST,
    MODE_PRIVATE,
    EngineHome,
    engine_home,
    home_conflict,
    host_agent_dir,
    with_home_flag,
)
from app.main import Engines
from app.translate import create_translator
from app.translate.base import TranslationError


def _settings(**env):
    """Build Settings from the environment without touching the process one."""
    saved = dict(os.environ)
    try:
        for key in ("GS_DOT_ENGINE_HOME", "PI_CODING_AGENT_DIR", "TRANSLATOR_CMD", "TRANSLATOR"):
            os.environ.pop(key, None)
        os.environ.update(env)
        return Settings()
    finally:
        os.environ.clear()
        os.environ.update(saved)


def _fake_gentle_shell(tmp_path, payload=None, *, exit_code=0, output=None):
    script = tmp_path / "gentle-shell"
    body = output if output is not None else json.dumps(payload or {})
    script.write_text(f"#!/bin/sh\ncat <<'EOF'\n{body}\nEOF\nexit {exit_code}\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


def test_private_home_is_the_env_dir_and_its_auth_json(tmp_path):
    settings = _settings(GS_DOT_ENGINE_HOME=str(tmp_path / "engine"))
    home = engine_home(settings)
    assert (home.mode, home.dir) == (MODE_PRIVATE, tmp_path / "engine")
    assert home.auth_path == tmp_path / "engine" / "auth.json"
    assert home.models_path == tmp_path / "engine" / "models.json"
    assert home.is_private


def test_settings_read_the_engine_home_env(tmp_path):
    assert _settings().engine_home == ""
    assert _settings(GS_DOT_ENGINE_HOME=str(tmp_path / "engine")).engine_home == str(tmp_path / "engine")


def test_private_mode_runs_gentle_shell_with_a_home_flag(tmp_path):
    settings = _settings(GS_DOT_ENGINE_HOME=str(tmp_path / "engine"), TRANSLATOR_CMD="gentle-shell --")
    translator = create_translator(settings)
    assert translator._argv()[:4] == ["gentle-shell", "--home", str(tmp_path / "engine"), "--"]
    assert "--mode" in translator._argv()


def test_private_mode_runs_pi_with_an_agent_dir(tmp_path):
    settings = _settings(GS_DOT_ENGINE_HOME=str(tmp_path / "engine"), TRANSLATOR_CMD="pi --")
    translator = create_translator(settings)
    assert translator._argv()[:4] == ["pi", "--agent-dir", str(tmp_path / "engine"), "--"]


def test_host_mode_keeps_the_command_untouched():
    settings = _settings(TRANSLATOR_CMD="gentle-shell --")
    assert create_translator(settings)._argv()[:2] == ["gentle-shell", "--"]


def test_home_flag_lands_before_the_wrapper_separator():
    assert with_home_flag(["gentle-shell", "--"], "/h") == ["gentle-shell", "--home", "/h", "--"]
    assert with_home_flag(["gentle-shell"], "/h") == ["gentle-shell", "--home", "/h"]
    assert with_home_flag(["/opt/bin/pi", "--"], "/h") == ["/opt/bin/pi", "--agent-dir", "/h", "--"]
    # An unknown wrapper keeps today's behaviour instead of getting a flag it may not know.
    assert with_home_flag(["my-engine", "--"], "/h") == ["my-engine", "--"]
    assert with_home_flag(["gentle-shell", "--"], None) == ["gentle-shell", "--"]


def test_host_dir_prefers_pi_coding_agent_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / "pi-home"))
    settings = _settings(TRANSLATOR_CMD="gentle-shell --")
    assert host_agent_dir(settings) == tmp_path / "pi-home"


def test_host_dir_asks_gentle_shell_where_its_home_is(tmp_path, monkeypatch):
    monkeypatch.delenv("PI_CODING_AGENT_DIR", raising=False)
    shell = _fake_gentle_shell(
        tmp_path,
        {"schema": "gentle-shell.version/v1", "home": {"mode": "isolated", "dir": str(tmp_path / "gs-home")}},
    )
    settings = _settings(TRANSLATOR_CMD=f"{shell} --")
    assert host_agent_dir(settings) == tmp_path / "gs-home"


def test_host_dir_falls_back_to_pis_own_home(tmp_path, monkeypatch):
    monkeypatch.delenv("PI_CODING_AGENT_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    shell = _fake_gentle_shell(tmp_path, exit_code=1, output="not json at all")
    settings = _settings(TRANSLATOR_CMD=f"{shell} --")
    assert host_agent_dir(settings) == tmp_path / "user" / ".pi" / "agent"


def test_host_dir_falls_back_when_the_probe_binary_is_missing(tmp_path, monkeypatch):
    monkeypatch.delenv("PI_CODING_AGENT_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    settings = _settings(TRANSLATOR_CMD=f"{tmp_path / 'does-not-exist'} --")
    assert host_agent_dir(settings) == tmp_path / "user" / ".pi" / "agent"


def test_host_mode_is_the_default():
    assert EngineHome().mode == MODE_HOST
    assert EngineHome(mode=MODE_HOST, dir=None).auth_path is None


# -- F1: private mode must reach the engine whatever the command is -------------


def test_private_mode_gives_any_engine_the_home_in_its_environment(tmp_path):
    home = tmp_path / "engine"
    settings = _settings(GS_DOT_ENGINE_HOME=str(home), TRANSLATOR_CMD="node cli.js")
    translator = create_translator(settings)

    # A wrapper we do not know cannot take a flag, but every engine inherits this.
    assert translator._argv()[:2] == ["node", "cli.js"]
    assert translator.child_env()[AGENT_DIR_ENV] == str(home)
    assert translator._refusal is None


def test_private_mode_keeps_the_wrapper_flag_and_the_environment(tmp_path):
    home = tmp_path / "engine"
    for command, flag in (("gentle-shell --", "--home"), ("pi --", "--agent-dir")):
        translator = create_translator(_settings(GS_DOT_ENGINE_HOME=str(home), TRANSLATOR_CMD=command))
        assert translator._argv()[:3] == [command.split()[0], flag, str(home)]
        assert translator.child_env()[AGENT_DIR_ENV] == str(home)


def test_host_mode_sets_no_engine_home_environment():
    translator = create_translator(_settings(TRANSLATOR_CMD="gentle-shell --"))
    assert translator.child_env() is None  # the daemon's environment, untouched


def test_an_engine_that_pins_its_own_home_is_a_conflict(tmp_path):
    other, home = tmp_path / "other", tmp_path / "engine"
    for command in (
        ["pi", "--agent-dir", str(other), "--"],
        ["pi", f"--agent-dir={other}", "--"],
        ["gentle-shell", "--home", str(other)],
        ["node", "cli.js", "--agent-dir", str(other)],
        # After the wrapper's `--` the flag still reaches the engine (L8 carry-over):
        # `gentle-shell -- --agent-dir /other` runs Pi with that other home.
        ["gentle-shell", "--", "--home", str(other)],
        ["gentle-shell", "--", "--agent-dir", str(other)],
        ["gentle-shell", "--", f"--agent-dir={other}"],
    ):
        assert home_conflict(command, str(home)), command
    # The same home, no flag at all, or no private home: nothing to refuse.
    assert home_conflict(["pi", "--agent-dir", str(home), "--"], str(home)) is None
    assert home_conflict(["node", "cli.js"], str(home)) is None
    assert home_conflict(["pi", "--agent-dir", str(other)], None) is None


def test_another_spelling_of_the_same_home_is_not_a_conflict(tmp_path, monkeypatch):
    """A relative path or a symlink to the private home is the same home (L8 carry-over)."""
    home = tmp_path / "engine"
    home.mkdir()
    link = tmp_path / "engine-link"
    link.symlink_to(home, target_is_directory=True)
    monkeypatch.chdir(tmp_path)

    for command in (
        ["pi", "--agent-dir", "engine", "--"],
        ["pi", "--agent-dir", "./engine/", "--"],
        ["pi", "--agent-dir", str(link), "--"],
        ["pi", "--agent-dir", "engine-link"],
        ["gentle-shell", "--", "--home", str(link)],
    ):
        assert home_conflict(command, str(home)) is None, command

    # A genuinely different home is still refused, however it is spelled.
    (tmp_path / "other").mkdir()
    assert home_conflict(["pi", "--agent-dir", "other"], str(home))


async def test_an_engine_pinning_another_home_after_the_wrapper_refuses_to_start(tmp_path, monkeypatch):
    """`TRANSLATOR_CMD="gentle-shell -- --agent-dir <other>"` is refused, not silently ignored."""
    other = tmp_path / "other"
    monkeypatch.chdir(tmp_path)
    translator = create_translator(
        _settings(GS_DOT_ENGINE_HOME=str(tmp_path / "engine"), TRANSLATOR_CMD=f"gentle-shell -- --agent-dir {other}")
    )
    with pytest.raises(TranslationError) as refused:
        await translator.start()
    assert "GS_DOT_ENGINE_HOME" in str(refused.value)
    assert translator._proc is None  # nothing was spawned


async def test_an_engine_pinning_another_home_refuses_to_start_with_a_clear_status(tmp_path):
    other = tmp_path / "other"
    settings = _settings(
        GS_DOT_ENGINE_HOME=str(tmp_path / "engine"),
        TRANSLATOR_CMD=f"pi --agent-dir {other} --",
    )
    translator = create_translator(settings)

    class FakeSTT:
        name = "fake-stt"

        def load(self):
            pass

    engines = Engines(None, translator=translator, stt=FakeSTT())
    await engines.warm_up()
    status = engines.status()
    assert status["translator"]["status"] == "error"
    assert "GS_DOT_ENGINE_HOME" in status["errors"]["translator"]


async def test_the_refusal_also_stops_a_lazy_start(tmp_path):
    translator = create_translator(
        _settings(
            GS_DOT_ENGINE_HOME=str(tmp_path / "engine"),
            TRANSLATOR_CMD=f"node cli.js --home {tmp_path / 'other'}",
        )
    )
    with pytest.raises(TranslationError) as refused:
        await translator.start()
    assert "GS_DOT_ENGINE_HOME" in str(refused.value)
    assert translator._proc is None  # nothing was spawned
