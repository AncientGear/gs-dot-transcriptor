"""Settings and model API: validation, persistence, and the WS broadcast."""

import json

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.main import create_app
from app.store import SettingsStore
from app.translate.base import TranslationError

MODELS = [
    {"provider": "fake", "id": "alpha", "name": "Alpha", "contextWindow": 32000},
    {"provider": "fake", "id": "beta", "name": "Beta", "reasoning": True},
    {"provider": "claude-bridge", "id": "claude-haiku-5-5", "name": "Claude Haiku 5.5"},
]


class FakeTranslator:
    name = "fake"
    model_error = None

    def __init__(self):
        self.current = MODELS[0]
        self.set_calls = []

    async def start(self):
        pass

    async def close(self):
        pass

    async def list_models(self):
        return list(MODELS)

    async def current_model(self):
        return self.current

    async def set_model(self, provider, model_id):
        for model in MODELS:
            if model["provider"] == provider and model["id"] == model_id:
                self.current = model
                self.set_calls.append(f"{provider}/{model_id}")
                return model
        raise TranslationError(f"model not available: {provider}/{model_id}")

    async def reset_model(self):
        self.set_calls.append("default")
        self.current = MODELS[0]
        return self.current


class FakeSTT:
    name = "fake-stt"


class FakeEngines:
    def __init__(self):
        self.stt = FakeSTT()
        self.translator = FakeTranslator()

    async def warm_up(self):
        pass

    def status(self):
        return {
            "stt": {"name": self.stt.name, "status": "ready"},
            "translator": {
                "name": self.translator.name,
                "status": "ready",
                "model": self.translator.current,
            },
            "languages": {"en": "English", "es": "Spanish"},
            "errors": {},
        }


@pytest.fixture
def engines():
    return FakeEngines()


@pytest.fixture
def store_path(tmp_path):
    return tmp_path / "settings.json"


@pytest.fixture
def token_path(tmp_path):
    return tmp_path / "token"


@pytest.fixture
def token(token_path):
    return auth.load_or_create_key(token_path)


@pytest.fixture
def client(engines, store_path, token_path, token):
    app = create_app(
        engines_factory=lambda store: engines,
        store=SettingsStore(store_path),
        token_path=token_path,
    )
    with TestClient(app) as client:
        # Every /api/* call needs the key (S2); the WS needs the hello below.
        client.headers["Authorization"] = f"Bearer {token}"
        yield client


def test_engines_get_the_saved_store_before_they_start(tmp_path, token_path):
    seen = []

    def factory(store):
        seen.append(store)
        return FakeEngines()

    store = SettingsStore(tmp_path / "settings.json")
    store.update({"translatorModel": "fake/beta"})
    with TestClient(create_app(engines_factory=factory, store=store, token_path=token_path)):
        pass
    assert seen == [store]


def test_engines_use_the_saved_choice(tmp_path):
    from app.main import Engines

    store = SettingsStore(tmp_path / "settings.json")
    store.update({"translatorModel": "opencode-go/claude-haiku-5-5"})

    engines = Engines(store)

    assert engines.translator._desired == "opencode-go/claude-haiku-5-5"


def test_models_lists_every_engine_model(client):
    data = client.get("/api/models").json()
    assert [f"{m['provider']}/{m['id']}" for m in data["models"]] == [
        "fake/alpha",
        "fake/beta",
        "claude-bridge/claude-haiku-5-5",
    ]
    assert data["current"]["id"] == "alpha"


DEFAULT_SETTINGS = {"translatorModel": None, "assistModel": None, "profile": "", "answerLang": "es"}


def test_settings_start_empty(client, store_path):
    assert client.get("/api/settings").json() == DEFAULT_SETTINGS
    assert not store_path.exists()


def test_put_applies_the_model_and_persists_it(client, engines, store_path):
    resp = client.put("/api/settings", json={"translatorModel": "fake/beta"})
    assert resp.status_code == 200
    assert resp.json() == {**DEFAULT_SETTINGS, "translatorModel": "fake/beta"}
    assert engines.translator.set_calls == ["fake/beta"]
    assert engines.translator.current["id"] == "beta"
    assert client.get("/api/settings").json() == {**DEFAULT_SETTINGS, "translatorModel": "fake/beta"}
    assert store_path.exists()
    assert client.get("/api/status").json()["translator"]["model"]["id"] == "beta"


def test_put_unknown_model_is_rejected_and_nothing_stored(client, engines, store_path):
    resp = client.put("/api/settings", json={"translatorModel": "fake/nope"})
    assert resp.status_code == 400
    assert "fake/nope" in resp.json()["error"]
    assert client.get("/api/settings").json() == DEFAULT_SETTINGS
    assert not store_path.exists()
    assert engines.translator.set_calls == []


def test_put_unknown_key_is_rejected_and_nothing_stored(client, store_path):
    resp = client.put("/api/settings", json={"translatorModel": "fake/beta", "nope": True})
    assert resp.status_code == 400
    assert "nope" in resp.json()["error"]
    assert client.get("/api/settings").json() == DEFAULT_SETTINGS
    assert not store_path.exists()


def test_put_null_returns_to_the_engine_default(client, engines):
    client.put("/api/settings", json={"translatorModel": "fake/beta"})
    resp = client.put("/api/settings", json={"translatorModel": None})
    assert resp.status_code == 200
    assert resp.json() == DEFAULT_SETTINGS
    assert engines.translator.set_calls[-1] == "default"


def test_hello_carries_the_current_model_and_settings_changes_are_broadcast(client, token):
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "hello", "token": token})
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        assert hello["translator"]["model"]["id"] == "alpha"

        assert client.put("/api/settings", json={"translatorModel": "fake/beta"}).status_code == 200
        assert ws.receive_json() == {
            "type": "settings",
            **DEFAULT_SETTINGS,
            "translatorModel": "fake/beta",
        }


def test_put_persists_profile_and_answer_lang(client, store_path):
    resp = client.put("/api/settings", json={"profile": "CV breve", "answerLang": "en"})
    assert resp.status_code == 200
    assert resp.json()["profile"] == "CV breve"
    assert resp.json()["answerLang"] == "en"
    assert client.get("/api/settings").json()["profile"] == "CV breve"
    assert client.get("/api/settings").json()["answerLang"] == "en"
    saved = json.loads(store_path.read_text())
    assert saved["profile"] == "CV breve" and saved["answerLang"] == "en"


def test_profile_over_the_limit_is_rejected_and_nothing_stored(client, store_path):
    assert client.put("/api/settings", json={"profile": "x" * 20_000}).status_code == 200
    before = store_path.read_bytes()
    resp = client.put("/api/settings", json={"profile": "y" * 20_001})
    assert resp.status_code == 400
    assert "20000" in resp.json()["error"]
    assert client.get("/api/settings").json()["profile"] == "x" * 20_000
    assert store_path.read_bytes() == before


def test_profile_is_never_logged(client, caplog):
    secret = "SECRETO-PERFIL-UNICO"
    with caplog.at_level("DEBUG"):
        assert client.put("/api/settings", json={"profile": secret}).status_code == 200
        assert client.get("/api/settings").status_code == 200
    assert secret not in caplog.text


def test_put_invalid_answer_lang_is_rejected_and_nothing_stored(client, store_path):
    resp = client.put("/api/settings", json={"answerLang": "fr"})
    assert resp.status_code == 400
    assert "answerLang" in resp.json()["error"]
    assert client.get("/api/settings").json()["answerLang"] == "es"
    assert not store_path.exists()


def test_saved_answer_lang_is_applied_to_new_sessions(client, token):
    assert client.put("/api/settings", json={"answerLang": "en"}).status_code == 200
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "hello", "token": token})
        assert ws.receive_json()["type"] == "hello"
        ws.send_json({"type": "config"})
        reply = ws.receive_json()
        assert reply["type"] == "config"
        assert reply["answerLang"] == "en"
        assert reply["interview"] is False


def test_a_message_whose_type_is_not_a_string_does_not_close_the_socket(client, token):
    """R3-003: a list/object/number as `type` is a bad message, not a dropped client."""
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "hello", "token": token})
        assert ws.receive_json()["type"] == "hello"
        for bad in (["auth_list"], {"nested": "object"}, 7):
            ws.send_json({"type": bad})
            message = ws.receive_json()
            assert message["type"] == "error", bad
        ws.send_json({"type": "ping"})  # the socket is still usable
        assert ws.receive_json() == {"type": "pong"}


def test_web_files_are_revalidated_so_an_updated_panel_is_never_stale(client):
    # The panel must pick up a changed app.js on its next load: no heuristic
    # caching, only revalidation against the ETag.
    for path in ("/", "/app.js", "/styles.css"):
        res = client.get(path)
        assert res.status_code == 200, path
        assert res.headers["cache-control"] == "no-cache", path
        assert res.headers.get("etag"), path
    etag = client.get("/app.js").headers["etag"]
    assert client.get("/app.js", headers={"If-None-Match": etag}).status_code == 304
