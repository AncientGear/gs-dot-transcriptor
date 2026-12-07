"""«Cuentas» over the WebSocket (S3): list providers, sign in, answer prompts, cancel, logout.

The engine (and so the sign-in helper) is replaced by backend/tests/fake_auth_helper.py:
the daemon's protocol, one-at-a-time rule, timeouts, kill-on-cancel and the
"never log secrets" rule are all real.
"""

import asyncio
import contextlib
import logging
import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import auth
from app.auth_helper import AuthHelper, AuthHelperError, Login
from app.engine_home import MODE_HOST, MODE_PRIVATE, EngineHome
from app.main import Engines, create_app
from app.store import SettingsStore

HELPER = (sys.executable, str(Path(__file__).with_name("fake_auth_helper.py")))
SECRET = "sk-no-debe-aparecer-en-ningun-log-9f3a"


class FakeSTT:
    name = "fake-stt"

    def load(self):
        pass


class RecordingTranslator:
    name = "fake"

    def __init__(self, *, fail_start=False):
        self.current = {"provider": "fake", "id": "alpha"}
        self.model_error = None
        self.calls = []
        self.fail_start = fail_start

    async def start(self):
        self.calls.append("start")
        if self.fail_start:
            raise RuntimeError("engine exploded")

    async def close(self):
        self.calls.append("close")

    async def restart(self):
        self.calls.append("restart")
        if self.fail_start:
            raise RuntimeError("engine exploded")

    async def list_models(self):
        self.calls.append("list")
        return [{"provider": "fake", "id": "alpha"}, {"provider": "fake", "id": "beta"}]

    async def current_model(self):
        return self.current

    async def set_model(self, provider, model_id):
        self.calls.append(f"set:{provider}/{model_id}")
        self.current = {"provider": provider, "id": model_id}
        return self.current

    async def reset_model(self):
        self.calls.append("reset")
        return self.current


class FakeEngines:
    def __init__(self):
        self.stt = FakeSTT()
        self.translator = RecordingTranslator()
        self.restarts = 0
        self.store = None
        self.errors = {}
        self.translator_status = "ready"
        self._engine_lock = asyncio.Lock()

    async def restart_translator(self):
        self.restarts += 1
        await Engines.restart_translator(self)  # the real restart logic, on a fake engine

    async def warm_up(self):
        pass

    def status(self):
        return {
            "stt": {"name": self.stt.name, "status": "ready"},
            "translator": {"name": self.translator.name, "status": "ready", "model": self.translator.current},
            "languages": {"en": "English", "es": "Spanish"},
            "errors": {},
        }


class Harness:
    """A daemon with a fake engine and the fake sign-in helper."""

    def __init__(self, tmp_path, monkeypatch, *, home=None, auth_timeout=5.0):
        self.engines = FakeEngines()
        self.store = SettingsStore(tmp_path / "settings.json")
        self.token_path = tmp_path / "token"
        self.token = auth.load_or_create_key(self.token_path)
        self.pidfile = tmp_path / "helper.pid"
        monkeypatch.setenv("GS_DOT_FAKE_AUTH_PIDFILE", str(self.pidfile))

        def factory(store):
            self.engines.store = store
            return self.engines

        self.app = create_app(
            engines_factory=factory,
            store=self.store,
            token_path=self.token_path,
            engine_home=home if home is not None else EngineHome(MODE_PRIVATE, tmp_path / "engine"),
            auth_helper_cmd=HELPER,
            auth_timeout=auth_timeout,
        )

    def __enter__(self):
        self.client = TestClient(self.app)
        self.client.__enter__()
        return self

    def __exit__(self, *exc):
        self.client.__exit__(*exc)

    def hello(self):
        return self.client.websocket_connect("/ws")

    def helper_pid(self, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.pidfile.exists():
                text = self.pidfile.read_text(encoding="utf-8").strip()
                if text:
                    return int(text)
            time.sleep(0.02)
        raise AssertionError("the fake helper never recorded its pid")

    @staticmethod
    def wait_dead(pid, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            except PermissionError:  # somebody else's process: not ours
                return False
            time.sleep(0.02)
        return False


@pytest.fixture
def harness(tmp_path, monkeypatch):
    with Harness(tmp_path, monkeypatch) as running:
        yield running


@contextlib.contextmanager
def open_session(harness):
    with harness.hello() as ws:
        ws.send_json({"type": "hello", "token": harness.token})
        assert ws.receive_json()["type"] == "hello"
        yield ws


def test_auth_messages_are_refused_before_the_hello(harness):
    with pytest.raises(WebSocketDisconnect) as closed:
        with harness.hello() as ws:
            ws.send_json({"type": "auth_list"})
            ws.receive_json()
    assert closed.value.code == auth.CLOSE_UNAUTHORIZED
    assert not harness.pidfile.exists()  # not even the helper was started


def test_list_reports_providers_and_the_private_engine_home(harness):
    with open_session(harness) as ws:
        ws.send_json({"type": "auth_list"})
        message = ws.receive_json()

    assert message["type"] == "auth_providers"
    assert message["mode"] == MODE_PRIVATE
    assert message["home"].endswith("engine")
    providers = {item["id"]: item for item in message["providers"]}
    assert providers["fake-oauth"]["methods"] == ["oauth", "api_key"]
    assert providers["fake-secret"]["connected"] is True
    assert providers["anthropic"]["unsupported"]["oauth"] == "Usá una API key de Anthropic"


def test_host_mode_is_reported_so_the_dot_can_warn(tmp_path, monkeypatch):
    home = EngineHome(MODE_HOST, tmp_path / "gs-home")
    with Harness(tmp_path / "host", monkeypatch, home=home) as other:
        with open_session(other) as ws:
            ws.send_json({"type": "auth_list"})
            message = ws.receive_json()
    assert message["mode"] == MODE_HOST
    assert message["home"] == str(tmp_path / "gs-home")


def test_login_relays_the_url_and_prompt_then_answers_and_succeeds(harness):
    with open_session(harness) as ws:
        ws.send_json({"type": "auth_login", "providerId": "fake-oauth", "method": "oauth"})
        url = ws.receive_json()
        prompt = ws.receive_json()
        ws.send_json({"type": "auth_answer", "id": prompt["id"], "value": "123456"})
        progress = ws.receive_json()
        finished = ws.receive_json()

    assert url == {"type": "auth_event", "kind": "auth_url", "url": "https://example.test/auth",
                   "instructions": "Pegá el código"}
    assert prompt["kind"] == "prompt" and prompt["secret"] is False
    assert prompt["message"] == "Código de verificación"
    assert progress == {"type": "auth_event", "kind": "progress", "message": "verificando el código"}
    assert finished == {"type": "auth_done", "ok": True}
    assert harness.engines.restarts == 1  # the engine is restarted to pick the credentials up


def test_a_successful_login_reapplies_the_saved_model(harness):
    harness.store.update({"translatorModel": "fake/beta"})
    with open_session(harness) as ws:
        ws.send_json({"type": "auth_login", "providerId": "fake-oauth", "method": "oauth"})
        assert ws.receive_json()["type"] == "auth_event"
        prompt = ws.receive_json()
        ws.send_json({"type": "auth_answer", "id": prompt["id"], "value": "123456"})
        assert ws.receive_json()["type"] == "auth_event"
        assert ws.receive_json() == {"type": "auth_done", "ok": True}
        # providers are re-listed after the change so the view shows the new state
        assert ws.receive_json()["type"] == "auth_providers"

    calls = harness.engines.translator.calls
    assert calls[:2] == ["restart", "list"]
    assert "set:fake/beta" in calls


def test_the_secret_answer_is_relayed_but_never_logged_or_echoed(harness, caplog):
    caplog.set_level(logging.DEBUG)
    seen = []
    with open_session(harness) as ws:
        ws.send_json({"type": "auth_login", "providerId": "fake-secret", "method": "api_key"})
        while True:
            message = ws.receive_json()
            seen.append(message)
            if message.get("kind") == "prompt":
                ws.send_json({"type": "auth_answer", "id": message["id"], "value": SECRET})
            if message["type"] == "auth_done":
                break
        seen.append(ws.receive_json())  # the providers re-list sent after a successful change
        ws.send_json({"type": "auth_list"})
        seen.append(ws.receive_json())

    # The helper reports the answer length, so the value did reach it.
    progress = [m for m in seen if m.get("kind") == "progress"]
    assert any(f"({len(SECRET)} caracteres)" in m.get("message", "") for m in progress)
    assert {"type": "auth_done", "ok": True} in seen
    assert SECRET not in caplog.text
    assert SECRET not in str(seen)
    prompts = [m for m in seen if m.get("kind") == "prompt"]
    assert prompts and all(prompt["secret"] is True for prompt in prompts)


def test_one_sign_in_at_a_time(harness):
    with open_session(harness) as first, open_session(harness) as second:
        first.send_json({"type": "auth_login", "providerId": "fake-hang", "method": "oauth"})
        assert first.receive_json()["kind"] == "progress"
        second.send_json({"type": "auth_login", "providerId": "fake-oauth", "method": "oauth"})
        refused = second.receive_json()
        assert refused["type"] == "auth_done" and refused["ok"] is False
        assert "en curso" in refused["error"]

        first.send_json({"type": "auth_cancel"})
        assert first.receive_json()["type"] == "auth_done"


def test_cancel_kills_the_helper(harness):
    with open_session(harness) as ws:
        ws.send_json({"type": "auth_login", "providerId": "fake-hang", "method": "oauth"})
        assert ws.receive_json()["kind"] == "progress"
        pid = harness.helper_pid()
        ws.send_json({"type": "auth_cancel"})
        finished = ws.receive_json()
    assert finished == {"type": "auth_done", "ok": False, "error": "cancelado"}
    assert Harness.wait_dead(pid)


def test_a_sign_in_that_never_finishes_times_out_and_kills_the_helper(tmp_path, monkeypatch):
    with Harness(tmp_path, monkeypatch, auth_timeout=0.3) as stub:
        with open_session(stub) as ws:
            ws.send_json({"type": "auth_login", "providerId": "fake-hang", "method": "oauth"})
            assert ws.receive_json()["kind"] == "progress"
            pid = stub.helper_pid()
            finished = ws.receive_json()
    assert finished["type"] == "auth_done" and finished["ok"] is False
    assert "tiempo" in finished["error"]
    assert Harness.wait_dead(pid)


def test_anthropic_oauth_is_refused_by_the_helper(harness):
    with open_session(harness) as ws:
        ws.send_json({"type": "auth_login", "providerId": "anthropic", "method": "oauth"})
        finished = ws.receive_json()
    assert finished == {"type": "auth_done", "ok": False, "error": "Usá una API key de Anthropic"}
    assert harness.engines.restarts == 0


def test_an_unknown_provider_is_refused(harness):
    with open_session(harness) as ws:
        ws.send_json({"type": "auth_login", "providerId": "nope", "method": "oauth"})
        finished = ws.receive_json()
    assert finished["ok"] is False and "nope" in finished["error"]


def test_logout_restarts_the_engine_and_relists_providers(harness):
    with open_session(harness) as ws:
        ws.send_json({"type": "auth_logout", "providerId": "fake-secret"})
        finished = ws.receive_json()
        providers = ws.receive_json()
    assert finished == {"type": "auth_done", "ok": True}
    assert providers["type"] == "auth_providers"
    assert harness.engines.restarts == 1
    assert harness.engines.translator.calls[:1] == ["restart"]


def test_an_answer_without_a_sign_in_is_an_error(harness):
    with open_session(harness) as ws:
        ws.send_json({"type": "auth_answer", "id": 1, "value": "x"})
        message = ws.receive_json()
    assert message["type"] == "error" and message["scope"] == "auth"


def test_an_empty_answer_is_not_forwarded(harness):
    with open_session(harness) as ws:
        ws.send_json({"type": "auth_login", "providerId": "fake-oauth", "method": "oauth"})
        assert ws.receive_json()["kind"] == "auth_url"
        prompt = ws.receive_json()
        ws.send_json({"type": "auth_answer", "id": prompt["id"], "value": ""})
        message = ws.receive_json()
        assert message["type"] == "error" and message["scope"] == "auth"
        ws.send_json({"type": "auth_cancel"})
        assert ws.receive_json()["type"] == "auth_done"


def test_closing_the_socket_cancels_the_sign_in(harness):
    with open_session(harness) as ws:
        ws.send_json({"type": "auth_login", "providerId": "fake-hang", "method": "oauth"})
        assert ws.receive_json()["kind"] == "progress"
        pid = harness.helper_pid()
    assert Harness.wait_dead(pid)


async def test_restart_reapplies_the_saved_model(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    store.update({"translatorModel": "fake/beta"})
    translator = RecordingTranslator()
    engines = Engines(store, translator=translator, stt=FakeSTT())
    await engines.restart_translator()

    assert translator.calls == ["restart", "list", "set:fake/beta"]
    assert engines.translator_status == "ready"
    assert "translator" not in engines.errors


async def test_restart_reports_a_failing_engine_without_crashing(tmp_path):
    translator = RecordingTranslator(fail_start=True)
    engines = Engines(None, translator=translator, stt=FakeSTT())
    await engines.restart_translator()

    assert translator.calls == ["restart"]
    assert engines.translator_status == "error"
    assert "engine exploded" in engines.errors["translator"]


class SlowStartTranslator(RecordingTranslator):
    """Its start() blocks until the test releases it, like a slow engine boot."""

    def __init__(self):
        super().__init__()
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def start(self):
        self.calls.append("start")
        self.started.set()
        await self.release.wait()

    async def restart(self):
        self.calls.append("restart")


async def test_restart_never_interleaves_with_the_first_start():
    translator = SlowStartTranslator()
    engines = Engines(None, translator=translator, stt=FakeSTT())

    warm = asyncio.create_task(engines.warm_up())
    await translator.started.wait()
    restart = asyncio.create_task(engines.restart_translator())
    await asyncio.sleep(0.02)
    # The restart waits: it must not close the engine the warm-up is starting.
    assert translator.calls == ["start"]

    translator.release.set()
    await warm
    await restart
    assert translator.calls == ["start", "restart", "list"]
    assert engines.translator_status == "ready"


# -- R1-001: a provider id cannot forge a log line ------------------------------


def test_a_forged_provider_id_cannot_inject_log_lines(harness, caplog):
    forged_login = "fake-oauth\nERROR gs-dot: fake log line from the attacker"
    forged_logout = "fake-secret\r\nWARNING gs-dot: another fake line"
    with caplog.at_level(logging.INFO, logger="gs-dot"):
        with open_session(harness) as ws:
            ws.send_json({"type": "auth_login", "providerId": forged_login, "method": "oauth"})
            assert ws.receive_json()["type"] == "auth_done"
            ws.send_json({"type": "auth_logout", "providerId": forged_logout})
            assert ws.receive_json()["type"] == "auth_done"

    lines = [record.getMessage() for record in caplog.records]
    assert any("inicio de sesión" in line for line in lines)
    assert any("sesión cerrada" in line for line in lines)
    assert all("\n" not in line and "\r" not in line for line in lines)
    # The id is still visible for support, just inert (repr-quoted).
    assert any("fake-oauth\\nERROR" in line for line in lines)


# -- the helper of a sign-in that never started must not stay running -----------


class DiesAfterStart(AuthHelper):
    """A helper that exits right after start(), so the login command cannot be sent."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.close_calls = 0

    async def start(self):
        await super().start()
        assert self._proc is not None
        await self._proc.wait()  # the helper is gone before it reads a single command

    async def close(self):
        self.close_calls += 1
        await super().close()


async def test_a_helper_that_dies_right_after_start_is_closed(tmp_path):
    helper = DiesAfterStart(
        (sys.executable, "-c", "raise SystemExit(0)"),
        auth_path=tmp_path / "auth.json",
        models_path=tmp_path / "models.json",
    )
    login = Login(helper, provider_id="fake-oauth", method="oauth", on_event=_never, timeout_s=5.0)

    with pytest.raises(AuthHelperError):
        await login.start()
    assert helper.close_calls == 1
    assert not helper.running  # the process was closed and reaped, not left behind
    assert login.finished is False  # nothing was started, so nothing to supervise


async def _never(event):
    raise AssertionError(f"unexpected event: {event!r}")
