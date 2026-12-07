"""Engine home selection (S3): host mode keeps today's behaviour, private mode uses GS_DOT_ENGINE_HOME."""

import json
import os
import stat

from app.config import Settings
from app.engine_home import MODE_HOST, MODE_PRIVATE, EngineHome, engine_home, host_agent_dir, with_home_flag
from app.translate import create_translator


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
