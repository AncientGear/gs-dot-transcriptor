"""Second engine for assist (S8): lazy start, shared across sessions, model setting, status."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from app import auth, main as main_module
from app.config import Settings
from app.main import Engines, create_app
from app.store import SettingsStore
from app.translate.base import TranslationError

MODELS = [
    {"provider": "fake", "id": "alpha", "name": "Alpha", "contextWindow": 32000},
    {"provider": "fake", "id": "beta", "name": "Beta", "reasoning": True},
    {"provider": "claude-bridge", "id": "claude-haiku-5-5", "name": "Claude Haiku 5.5"},
]


def find_model(value):
    if not value:
        return MODELS[0]
    for model in MODELS:
        if f"{model['provider']}/{model['id']}" == value:
            return model
    return MODELS[0]


class FakeEngine:
    name = "fake"

    def __init__(self, model=None, *, fail_start=False):
        self.current = find_model(model)
        self.model_error = None
        self.model_arg = model
        self._desired = model
        self.fail_start = fail_start
        self.start_calls = 0
        self.close_calls = 0
        self.restart_calls = 0
        self.list_calls = 0
        self.set_calls = []
        self.complete_calls = []

    async def start(self):
        self.start_calls += 1
        if self.fail_start:
            raise RuntimeError("assist engine exploded")
        self.current = find_model(self._desired)

    async def close(self):
        self.close_calls += 1

    async def restart(self):
        self.restart_calls += 1
        if self.fail_start:
            raise RuntimeError("assist engine exploded")
        self.current = find_model(self._desired)

    async def list_models(self):
        self.list_calls += 1
        return list(MODELS)

    async def current_model(self):
        return self.current

    async def set_model(self, provider, model_id):
        value = f"{provider}/{model_id}"
        for model in MODELS:
            if model["provider"] == provider and model["id"] == model_id:
                self.current = model
                self.set_calls.append(value)
                self._desired = value
                return model
        raise TranslationError(f"model not available: {value}")

    async def reset_model(self):
        self.set_calls.append("default")
        self.current = MODELS[0]
        self._desired = None
        return self.current

    async def complete(self, prompt):
        self.complete_calls.append(prompt)
        return '{"is_question": true, "question": "Q?", "points": ["a", "b", "c"], "answer": "A"}'

    async def translate(self, text, *, target_lang, source_lang, context, on_delta=None):
        return text


class FakeSTT:
    name = "fake-stt"

    def load(self):
        pass


def wait_for(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition was not reached in time")


class Harness:
    def __init__(self, tmp_path, *, fail_assist_start=False):
        self.translator = FakeEngine()
        self.assists = []
        self.store_path = tmp_path / "settings.json"
        self.token_path = tmp_path / "token"
        self.token = auth.load_or_create_key(self.token_path)
        self.store = SettingsStore(self.store_path)
        self.engines = None

        def assist_factory(model):
            engine = FakeEngine(model, fail_start=fail_assist_start)
            self.assists.append(engine)
            return engine

        def engines_factory(store):
            self.engines = Engines(
                store,
                translator=self.translator,
                stt=FakeSTT(),
                assist_factory=assist_factory,
            )
            return self.engines

        self.app = create_app(
            engines_factory=engines_factory,
            store=self.store,
            token_path=self.token_path,
        )

    def __enter__(self):
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.client.headers["Authorization"] = f"Bearer {self.token}"
        return self

    def __exit__(self, *exc):
        self.client.__exit__(*exc)

    def hello(self, ws):
        ws.send_json({"type": "hello", "token": self.token})
        message = ws.receive_json()
        assert message["type"] == "hello"
        return message


def test_assist_status_is_idle_and_the_engine_starts_lazily_on_interview(tmp_path):
    with Harness(tmp_path) as h:
        wait_for(lambda: h.translator.start_calls == 1)
        status = h.client.get("/api/status").json()
        assert status["assist"] == {
            "name": "fake",
            "status": "idle",
            "model": None,
            "modelError": None,
        }
        assert h.assists == []

        with h.client.websocket_connect("/ws") as ws:
            hello = h.hello(ws)
            assert hello["assist"]["status"] == "idle"
            ws.send_json({"type": "config", "interview": False})
            assert ws.receive_json()["type"] == "config"
            time.sleep(0.05)
            assert h.assists == []

            ws.send_json({"type": "config", "interview": True})
            assert ws.receive_json()["type"] == "config"
            wait_for(lambda: h.assists and h.assists[0].start_calls == 1)
            wait_for(lambda: h.client.get("/api/status").json()["assist"]["status"] == "ready")
            status = h.client.get("/api/status").json()
            assert status["assist"]["name"] == "fake"
            assert status["assist"]["model"]["id"] == "alpha"
            # Only one process for all sessions: translation was not restarted.
            assert h.translator.start_calls == 1
            assert h.translator.restart_calls == 0

        wait_for(lambda: h.assists[0].close_calls == 1)
        wait_for(lambda: h.client.get("/api/status").json()["assist"]["status"] == "idle")


def test_assist_engine_is_reused_across_sessions_and_stops_when_none_use_it(tmp_path):
    with Harness(tmp_path) as h:
        with h.client.websocket_connect("/ws") as ws1:
            h.hello(ws1)
            ws1.send_json({"type": "config", "interview": True})
            assert ws1.receive_json()["type"] == "config"
            wait_for(lambda: h.assists and h.assists[0].start_calls == 1)

            with h.client.websocket_connect("/ws") as ws2:
                h.hello(ws2)
                ws2.send_json({"type": "config", "interview": True})
                assert ws2.receive_json()["type"] == "config"
                time.sleep(0.05)
                assert len(h.assists) == 1
                assert h.assists[0].start_calls == 1  # shared: never started twice

            wait_for(lambda: h.client.get("/api/status").json()["assist"]["status"] == "ready")
            assert h.assists[0].close_calls == 0  # the first session still uses it

        wait_for(lambda: h.assists[0].close_calls == 1)
        wait_for(lambda: h.client.get("/api/status").json()["assist"]["status"] == "idle")


def test_put_assist_model_validates_persists_and_stays_lazy(tmp_path):
    with Harness(tmp_path) as h:
        wait_for(lambda: h.translator.start_calls == 1)
        assert h.client.get("/api/settings").json()["assistModel"] is None

        resp = h.client.put("/api/settings", json={"assistModel": "fake/beta"})
        assert resp.status_code == 200
        assert resp.json()["assistModel"] == "fake/beta"
        assert h.client.get("/api/settings").json()["assistModel"] == "fake/beta"
        assert json.loads(h.store_path.read_text())["assistModel"] == "fake/beta"
        assert h.assists == []  # validating/saving never starts the second engine
        assert h.client.get("/api/status").json()["assist"]["status"] == "idle"

        before = h.store_path.read_bytes()
        bad = h.client.put("/api/settings", json={"assistModel": "fake/nope"})
        assert bad.status_code == 400
        assert "fake/nope" in bad.json()["error"]
        assert h.store_path.read_bytes() == before
        assert h.client.get("/api/settings").json()["assistModel"] == "fake/beta"

        empty = h.client.put("/api/settings", json={"assistModel": ""})
        assert empty.status_code == 200 and empty.json()["assistModel"] is None
        null = h.client.put("/api/settings", json={"assistModel": None})
        assert null.status_code == 200 and null.json()["assistModel"] is None


def test_saved_assist_model_is_used_when_the_assist_engine_starts(tmp_path):
    with Harness(tmp_path) as h:
        assert h.client.put("/api/settings", json={"assistModel": "fake/beta"}).status_code == 200
        with h.client.websocket_connect("/ws") as ws:
            h.hello(ws)
            ws.send_json({"type": "config", "interview": True})
            assert ws.receive_json()["type"] == "config"
            wait_for(lambda: h.assists and h.assists[0].start_calls == 1)
            assert h.assists[0].model_arg == "fake/beta"
            wait_for(lambda: h.client.get("/api/status").json()["assist"]["status"] == "ready")
            assert h.client.get("/api/status").json()["assist"]["model"]["id"] == "beta"


def test_assist_model_applies_live_and_follows_translation(tmp_path):
    with Harness(tmp_path) as h:
        with h.client.websocket_connect("/ws") as ws:
            h.hello(ws)
            ws.send_json({"type": "config", "interview": True})
            assert ws.receive_json()["type"] == "config"
            wait_for(lambda: h.assists and h.assists[0].start_calls == 1)
            wait_for(lambda: h.client.get("/api/status").json()["assist"]["status"] == "ready")
            assist = h.assists[0]

            assert h.client.put("/api/settings", json={"assistModel": "fake/beta"}).status_code == 200
            assert assist.set_calls == ["fake/beta"]
            assert h.translator.set_calls == []
            assert h.client.get("/api/status").json()["assist"]["model"]["id"] == "beta"

            # An explicit assist model does not follow a translation change...
            resp = h.client.put("/api/settings", json={"translatorModel": "claude-bridge/claude-haiku-5-5"})
            assert resp.status_code == 200
            assert h.translator.set_calls == ["claude-bridge/claude-haiku-5-5"]
            assert assist.set_calls == ["fake/beta"]

            # ...but "same as translation" makes it follow, live.
            resp = h.client.put("/api/settings", json={"assistModel": None})
            assert resp.status_code == 200
            assert assist.set_calls[-1] == "claude-bridge/claude-haiku-5-5"
            assert h.client.get("/api/status").json()["assist"]["model"]["id"] == "claude-haiku-5-5"

            resp = h.client.put("/api/settings", json={"translatorModel": "fake/beta"})
            assert resp.status_code == 200
            assert assist.set_calls[-1] == "fake/beta"


def test_assist_start_failure_is_reported_without_affecting_translation(tmp_path):
    with Harness(tmp_path, fail_assist_start=True) as h:
        with h.client.websocket_connect("/ws") as ws:
            h.hello(ws)
            ws.send_json({"type": "config", "interview": True})
            assert ws.receive_json()["type"] == "config"
            wait_for(lambda: h.assists and h.assists[0].start_calls == 1)
            wait_for(lambda: h.client.get("/api/status").json()["assist"]["status"] == "error")
            status = h.client.get("/api/status").json()
            assert status["translator"]["status"] == "ready"
            assert "exploded" in status["errors"]["assist"]
            assert status["assist"]["status"] == "error"


async def test_sign_in_restart_restarts_assist_only_if_it_was_started(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    store.update({"translatorModel": "fake/alpha", "assistModel": "fake/beta"})
    translator = FakeEngine()
    assists = []

    def assist_factory(model):
        engine = FakeEngine(model)
        assists.append(engine)
        return engine

    engines = Engines(store, translator=translator, stt=FakeSTT(), assist_factory=assist_factory)
    await engines.restart_translator()
    assert translator.restart_calls == 1
    assert assists == []  # an idle assist engine is not started by a sign-in restart

    await engines.ensure_assist()
    await engines.restart_translator()
    assert translator.restart_calls == 2
    assert assists[0].restart_calls == 1
    assert assists[0].set_calls[-1] == "fake/beta"  # saved assist model re-applied


async def test_assist_engine_is_built_with_the_translators_configuration(tmp_path, monkeypatch):
    created = []

    class MinimalEngine:
        name = "minimal"

        def __init__(self, model):
            self.model = model
            self.current = None
            self.model_error = None

        async def start(self):
            pass

        async def close(self):
            pass

    def fake_create(config, *, model=None):
        engine = MinimalEngine(model)
        created.append((config, model, engine))
        return engine

    monkeypatch.setattr(main_module, "create_translator", fake_create)
    store = SettingsStore(tmp_path / "settings.json")
    store.update({"translatorModel": "fake/beta"})
    engines = Engines(store, stt=FakeSTT())
    assert len(created) == 1  # assist is not built until it is needed

    await engines.ensure_assist()
    assert len(created) == 2
    translator_config, translator_model, _ = created[0]
    assist_config, assist_model, _ = created[1]
    assert assist_config is translator_config  # same command/home/env configuration
    assert translator_model == "fake/beta"
    assert assist_model == "fake/beta"  # follows the translation model by default

    await engines.close()


async def test_engines_start_assist_when_given_the_runtime_settings_object(monkeypatch):
    created = []

    class MinimalEngine:
        name = "minimal"

        def __init__(self, model):
            self.model = model
            self.current = None
            self.model_error = None

        async def start(self):
            pass

        async def close(self):
            pass

    def fake_create(config, *, model=None):
        engine = MinimalEngine(model)
        created.append((config, model, engine))
        return engine

    monkeypatch.setattr(main_module, "create_translator", fake_create)
    # The engine accepts the runtime settings in the store position (no assist_model attr).
    engines = Engines(Settings(), stt=FakeSTT())
    await engines.ensure_assist()
    assert len(created) == 2  # translator + assist factory call
    assert engines.assist_status == "ready"
    await engines.close()