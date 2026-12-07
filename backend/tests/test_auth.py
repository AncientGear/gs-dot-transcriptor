"""Access key (S2): key file, HTTP/WS authentication, Origin allowlist, challenge."""

import hashlib
import hmac
import logging
import os
import stat
import sys

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import auth
from app.main import create_app
from app.store import SettingsStore

PORT = 4318
LOCAL = f"http://127.0.0.1:{PORT}"
LOCALHOST = f"http://localhost:{PORT}"


class FakeTranslator:
    name = "fake"
    model_error = None

    def __init__(self):
        self.current = {"provider": "fake", "id": "alpha", "name": "Alpha"}

    async def start(self):
        pass

    async def close(self):
        pass

    async def list_models(self):
        return [self.current]

    async def current_model(self):
        return self.current

    async def set_model(self, provider, model_id):
        return self.current

    async def reset_model(self):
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
            "translator": {"name": "fake", "status": "ready", "model": self.translator.current},
            "languages": {"en": "English", "es": "Spanish"},
            "errors": {},
        }


@pytest.fixture
def engines():
    return FakeEngines()


@pytest.fixture
def token_path(tmp_path):
    return tmp_path / "config" / "token"


@pytest.fixture
def app(engines, token_path):
    store = SettingsStore(token_path.parent / "settings.json")
    return create_app(
        engines_factory=lambda saved: engines,
        store=store,
        token_path=token_path,
        port=PORT,
        hello_timeout=0.2,
    )


@pytest.fixture
def client(app):
    with TestClient(app) as client:
        yield client


@pytest.fixture
def token(token_path):
    return auth.load_or_create_key(token_path)


def bearer(key):
    return {"Authorization": f"Bearer {key}"}


# ---------------------------------------------------------------- key file


def test_key_is_created_once_with_private_permissions(tmp_path):
    path = tmp_path / "cfg" / "token"

    key = auth.load_or_create_key(path)

    assert len(key) == 43  # secrets.token_urlsafe(32) -> 256 bits, 43 chars
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert path.read_text().strip() == key
    assert auth.load_or_create_key(path) == key  # reused, never rotated


def test_each_daemon_home_gets_its_own_random_key(tmp_path):
    keys = {auth.load_or_create_key(tmp_path / f"home{n}" / "token") for n in range(3)}
    assert len(keys) == 3


def test_wrong_file_permissions_are_fixed_when_the_file_is_ours(tmp_path, caplog):
    path = tmp_path / "token"
    path.write_text("abc123\n", encoding="ascii")
    os.chmod(path, 0o644)

    with caplog.at_level(logging.WARNING):
        assert auth.load_or_create_key(path) == "abc123"

    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert any("0600" in record.getMessage() for record in caplog.records)


def test_wrong_directory_permissions_are_fixed(tmp_path):
    directory = tmp_path / "cfg"
    directory.mkdir(mode=0o755)

    auth.load_or_create_key(directory / "token")

    assert stat.S_IMODE(directory.stat().st_mode) == 0o700


def test_empty_key_file_is_refused_with_a_clear_error(tmp_path):
    path = tmp_path / "token"
    path.write_text("\n", encoding="ascii")
    os.chmod(path, 0o600)

    with pytest.raises(auth.AccessKeyError, match="empty"):
        auth.load_or_create_key(path)


def test_startup_logs_the_key_file_path_and_never_the_key(token_path, engines, caplog):
    key = auth.load_or_create_key(token_path)
    app = create_app(engines_factory=lambda saved: engines, token_path=token_path, port=PORT)

    with caplog.at_level(logging.INFO), TestClient(app):
        pass

    text = "\n".join(record.getMessage() for record in caplog.records)
    assert key not in text
    assert str(token_path) in text


class FakeTty:
    def isatty(self):
        return True

    def write(self, text):
        pass

    def flush(self):
        pass


def test_startup_prints_the_ui_url_with_the_key_only_on_a_tty(monkeypatch, caplog):
    monkeypatch.delenv("GS_DOT_VPS", raising=False)
    monkeypatch.setattr(auth, "_in_container", lambda: False)
    monkeypatch.setattr(sys, "stdout", FakeTty())

    with caplog.at_level(logging.INFO):
        auth.log_startup_hint("s3cret", "/tmp/token", host="127.0.0.1", port=4318)

    text = "\n".join(record.getMessage() for record in caplog.records)
    assert "http://127.0.0.1:4318/#token=s3cret" in text


def test_startup_never_prints_the_key_when_not_a_tty(monkeypatch, caplog):
    monkeypatch.delenv("GS_DOT_VPS", raising=False)
    monkeypatch.setattr(auth, "_in_container", lambda: False)

    with caplog.at_level(logging.INFO):
        auth.log_startup_hint("s3cret", "/tmp/token", host="127.0.0.1", port=4318)

    text = "\n".join(record.getMessage() for record in caplog.records)
    assert "s3cret" not in text
    assert "/tmp/token" in text


def test_startup_never_prints_the_key_in_docker_or_on_a_vps(monkeypatch, caplog):
    monkeypatch.setattr(sys, "stdout", FakeTty())
    monkeypatch.setenv("GS_DOT_VPS", "1")

    with caplog.at_level(logging.INFO):
        auth.log_startup_hint("s3cret", "/tmp/token", host="0.0.0.0", port=4318)

    text = "\n".join(record.getMessage() for record in caplog.records)
    assert "s3cret" not in text
    assert "/tmp/token" in text


# ---------------------------------------------------------------- HTTP


def test_api_requires_the_key(client):
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", headers=bearer("wrong")).status_code == 401
    assert client.get("/api/settings", headers={"Authorization": "Basic abc"}).status_code == 401


def test_api_with_the_key_answers(client, token):
    assert client.get("/api/status", headers=bearer(token)).status_code == 200
    assert client.get("/api/models", headers=bearer(token)).status_code == 200
    assert client.get("/api/settings", headers=bearer(token)).status_code == 200


def test_health_stays_open_and_reveals_nothing(client):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"ok": True}
    assert client.get("/health", headers={"Origin": "http://evil.example"}).status_code == 200


def test_settings_put_needs_the_key_and_is_unchanged_with_it(client, token, token_path):
    refused = client.put("/api/settings", json={"translatorModel": "fake/alpha"})
    assert refused.status_code == 401
    assert client.get("/api/settings", headers=bearer(token)).json() == {"translatorModel": None}

    saved = client.put("/api/settings", json={"translatorModel": "fake/alpha"}, headers=bearer(token))
    assert saved.status_code == 200
    assert saved.json() == {"translatorModel": "fake/alpha"}
    assert client.get("/api/settings", headers=bearer(token)).json() == {"translatorModel": "fake/alpha"}


def test_api_rejects_a_foreign_origin_even_with_the_key(client, token):
    res = client.get("/api/status", headers={**bearer(token), "Origin": "http://evil.example"})
    assert res.status_code == 403


def test_api_accepts_the_daemon_origins(client, token):
    for origin in (LOCAL, LOCALHOST):
        res = client.get("/api/status", headers={**bearer(token), "Origin": origin})
        assert res.status_code == 200, origin


def test_api_accepts_extra_origins_from_the_environment(engines, tmp_path, monkeypatch):
    monkeypatch.setenv("GS_DOT_ALLOWED_ORIGINS", '["http://10.0.0.5:4318", "https://dot.example"]')
    path = tmp_path / "token"
    key = auth.load_or_create_key(path)
    app = create_app(
        engines_factory=lambda saved: engines, token_path=path, port=PORT, hello_timeout=0.2
    )

    with TestClient(app) as client:
        for origin in ("http://10.0.0.5:4318", "https://dot.example"):
            assert client.get("/api/status", headers={**bearer(key), "Origin": origin}).status_code == 200


# ---------------------------------------------------------------- Origin parsing


def test_parse_allowed_origins_accepts_json_and_comma_lists():
    assert auth.parse_allowed_origins("") == set()
    assert auth.parse_allowed_origins("http://a:1, http://b:2") == {"http://a:1", "http://b:2"}
    assert auth.parse_allowed_origins('["http://a:1"]') == {"http://a:1"}
    assert auth.parse_allowed_origins("http://A:1/") == {"http://a:1"}


def test_origin_check_without_an_origin_header_is_allowed():
    assert auth.origin_allowed(None, {LOCAL})
    assert auth.origin_allowed("", {LOCAL})
    assert auth.origin_allowed(LOCAL, {LOCAL})
    assert not auth.origin_allowed("http://evil.example", {LOCAL})


# ---------------------------------------------------------------- WebSocket


def test_ws_without_hello_is_closed_4401(client):
    with client.websocket_connect("/ws") as ws:
        with pytest.raises(WebSocketDisconnect) as err:
            ws.receive_json()
    assert err.value.code == 4401


def test_ws_with_a_wrong_token_is_closed_4401_and_leaks_no_status(client, token):
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "hello", "token": token + "x"})
        with pytest.raises(WebSocketDisconnect) as err:
            ws.receive_json()  # a status message would arrive first
    assert err.value.code == 4401


def test_ws_with_a_non_hello_first_message_is_closed_4401(client, token):
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "targetLang": "es", "token": token})
        with pytest.raises(WebSocketDisconnect) as err:
            ws.receive_json()
    assert err.value.code == 4401


def test_ws_binary_frame_before_hello_is_closed_4401(client):
    with client.websocket_connect("/ws") as ws:
        ws.send_bytes(b"\x00\x00\x00\x00")
        with pytest.raises(WebSocketDisconnect) as err:
            ws.receive_json()
    assert err.value.code == 4401


def test_ws_with_the_key_gets_the_status_hello(client, token):
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "hello", "token": token})
        hello = ws.receive_json()
    assert hello["type"] == "hello"
    assert hello["stt"]["status"] == "ready"


def test_ws_rejects_a_foreign_origin_with_4403(client, token):
    with client.websocket_connect("/ws", headers={"Origin": "http://evil.example"}) as ws:
        with pytest.raises(WebSocketDisconnect) as err:
            ws.receive_json()
    assert err.value.code == 4403


def test_ws_accepts_the_daemon_origin_with_the_key(client, token):
    for origin in (LOCAL, LOCALHOST):
        with client.websocket_connect("/ws", headers={"Origin": origin}) as ws:
            ws.send_json({"type": "hello", "token": token})
            assert ws.receive_json()["type"] == "hello"


# ---------------------------------------------------------------- challenge


def test_challenge_answers_with_the_hmac_of_the_nonce(client, token):
    nonce = "0123456789abcdef0123456789abcdef"
    res = client.post("/api/auth/challenge", json={"nonce": nonce}, headers=bearer(token))
    expected = hmac.new(token.encode("utf-8"), nonce.encode("utf-8"), hashlib.sha256).hexdigest()
    assert res.status_code == 200
    assert res.json() == {"algorithm": "hmac-sha256", "hmac": expected}


def test_challenge_answer_changes_with_the_nonce(client, token):
    first = client.post("/api/auth/challenge", json={"nonce": "a" * 32}, headers=bearer(token)).json()
    second = client.post("/api/auth/challenge", json={"nonce": "b" * 32}, headers=bearer(token)).json()
    assert first["hmac"] != second["hmac"]


def test_challenge_needs_the_key(client):
    assert client.post("/api/auth/challenge", json={"nonce": "a" * 32}).status_code == 401
    assert client.post(
        "/api/auth/challenge", json={"nonce": "a" * 32}, headers=bearer("wrong")
    ).status_code == 401


def test_challenge_rejects_a_bad_nonce(client, token):
    for body in ({"nonce": 5}, {"nonce": ""}, {"nonce": "a" * 600}, {}):
        assert client.post("/api/auth/challenge", json=body, headers=bearer(token)).status_code == 400
