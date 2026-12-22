"""HTTP + WebSocket entry point. Serves the web UI, the settings/models API and /ws."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from collections.abc import Callable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import auth
from .accounts import Accounts
from .auth_helper import AuthClient
from .config import SUPPORTED_LANGS, settings
from .engine_home import EngineHome, engine_home as engine_home_for
from .session import ListeningSession
from .store import ALLOWED_KEYS, SettingsStore, validate_changes
from .stt import create_stt
from .translate import create_translator
from .translate.base import TranslationError

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("gs-dot")

WEB_DIR = Path(os.environ.get("WEB_DIR", Path(__file__).resolve().parents[2] / "web"))
MAX_FRAME_BYTES = 256 * 1024  # ~8 s of 16 kHz PCM16; the browser sends ~100 ms chunks
HELLO_TIMEOUT_S = 5.0  # a client that never sends its hello is disconnected (S2)
AUTH_MESSAGES = frozenset({"auth_list", "auth_login", "auth_answer", "auth_cancel", "auth_logout"})


async def _authenticated(ws: WebSocket, key: str, timeout: float) -> bool:
    """Wait for the client hello and compare the token in constant time (S2)."""
    try:
        message = await asyncio.wait_for(ws.receive(), timeout=timeout)
    except (TimeoutError, WebSocketDisconnect):
        return False
    if message.get("type") != "websocket.receive":  # binary frames and disconnects are refused
        return False
    text = message.get("text")
    if text is None:
        return False
    try:
        hello = json.loads(text)
    except json.JSONDecodeError:
        return False
    if not isinstance(hello, dict) or hello.get("type") != "hello":
        return False
    return auth.matches(key, hello.get("token"))


class Engines:
    """Shared, slow-to-start engines, warmed up in the background."""

    def __init__(self, store: SettingsStore | None = None, *, translator=None, stt=None) -> None:
        self.store = store
        # The saved choice wins; TRANSLATOR_MODEL is only the initial default (S4).
        saved = store.translator_model if store is not None else None
        initial = saved if saved is not None else (settings.translator_model or None)
        self.stt = stt if stt is not None else create_stt(settings)
        self.translator = translator if translator is not None else create_translator(settings, model=initial)
        self.stt_status = "loading"
        self.translator_status = "starting"
        self.errors: dict[str, str] = {}
        # Serialises the first start and the post-sign-in restarts (S3): they must
        # never interleave, or one would kill the engine the other is waiting on.
        self._engine_lock = asyncio.Lock()

    async def restart_translator(self) -> None:
        """Restart the engine so it reads new credentials, then re-apply the saved model (S3).

        ``restart()`` waits for a running translation, and ``start()`` already
        re-applies the desired model; listing first proves the engine answers
        again, and the explicit ``set_model`` covers an engine that came back on
        its own default.
        """
        async with self._engine_lock:
            saved = self.store.translator_model if self.store is not None else None
            self.translator_status = "restarting"
            try:
                await self.translator.restart()
            except Exception as exc:
                log.error("no pude reiniciar el motor de traducción: %s", exc)
                self.translator_status = "error"
                self.errors["translator"] = str(exc)
                return
            self.translator_status = "ready"
            self.errors.pop("translator", None)
            try:
                await self.translator.list_models()
            except Exception as exc:  # the catalog is only a warm-up here
                log.warning("el motor no listó sus modelos tras el inicio de sesión: %s", exc)
            if saved:
                provider, _, model_id = saved.partition("/")
                try:
                    await self.translator.set_model(provider, model_id)
                except TranslationError as exc:
                    log.warning("el modelo guardado %s no está disponible: %s", saved, exc)

    async def warm_up(self) -> None:
        await asyncio.gather(self._warm_stt(), self._warm_translator())

    async def _warm_stt(self) -> None:
        try:
            await asyncio.get_running_loop().run_in_executor(None, self.stt.load)
            self.stt_status = "ready"
        except Exception as exc:
            log.exception("STT failed to load")
            self.stt_status, self.errors["stt"] = "error", str(exc)

    async def _warm_translator(self) -> None:
        async with self._engine_lock:
            try:
                await self.translator.start()
                self.translator_status = "ready"
            except Exception as exc:
                # Not fatal: the translator retries on the next segment.
                log.error("translator failed to start: %s", exc)
                self.translator_status, self.errors["translator"] = "error", str(exc)

    def status(self) -> dict:
        translator = self.translator
        return {
            "stt": {"name": self.stt.name, "status": self.stt_status},
            "translator": {
                "name": translator.name,
                "status": self.translator_status,
                "model": getattr(translator, "current", None),
                "modelError": getattr(translator, "model_error", None),
            },
            "languages": SUPPORTED_LANGS,
            "errors": self.errors,
        }


class RevalidatedStaticFiles(StaticFiles):
    """The web UI, always revalidated (``Cache-Control: no-cache`` + ETag).

    Without it the shell's Chromium caches app.js heuristically and keeps
    running an old panel after an update; a 304 keeps reloads cheap.
    """

    # get_response is a coroutine in every Starlette version (file_response is
    # not async in some), so the header is set after awaiting it.
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def create_app(
    *,
    engines_factory: Callable[[SettingsStore], Engines] = Engines,
    store: SettingsStore | None = None,
    token_path: Path | str | None = None,
    port: int | None = None,
    hello_timeout: float = HELLO_TIMEOUT_S,
    engine_home: EngineHome | None = None,
    auth_helper_cmd: Sequence[str] | None = None,
    auth_timeout: float | None = None,
) -> FastAPI:
    """Build the app; tests inject a fake engine factory, a store, a key path and the engine home."""

    @asynccontextmanager
    async def lifespan(instance: FastAPI):
        saved = store if store is not None else SettingsStore()
        # The access key is created once per daemon home and reused (S2).
        key_path = Path(token_path) if token_path is not None else auth.token_path()
        instance.state.access_key = auth.load_or_create_key(key_path)
        auth.log_startup_hint(instance.state.access_key, key_path, host=settings.host, port=app_port)
        # Which agent home the engine (and so the sign-ins) uses (S3).
        home = engine_home if engine_home is not None else await asyncio.to_thread(engine_home_for, settings)
        instance.state.engine_home = home
        instance.state.auth_client = AuthClient(
            command=auth_helper_cmd if auth_helper_cmd is not None else settings.auth_helper_cmd,
            home=home,
            sdk=settings.auth_helper_sdk,
            login_timeout_s=auth_timeout if auth_timeout is not None else settings.auth_login_timeout_s,
            list_timeout_s=settings.auth_list_timeout_s,
        )
        instance.state.auth_lock = asyncio.Lock()
        # The engines read the saved model here, before they start (S4).
        engines = engines_factory(saved)
        instance.state.engines = engines
        instance.state.store = saved
        instance.state.clients = set()
        warm = asyncio.create_task(engines.warm_up())
        try:
            yield
        finally:
            warm.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await warm
            await engines.translator.close()

    app_port = settings.port if port is None else port
    app = FastAPI(title="gs-dot-transcriptor", lifespan=lifespan)
    app.state.engines = None
    app.state.store = store
    app.state.clients = set()
    app.state.access_key = ""
    app.state.hello_timeout = hello_timeout
    app.state.engine_home = engine_home
    app.state.auth_client = None
    app.state.auth_lock = None
    app.state.allowed_origins = auth.default_origins(app_port) | auth.parse_allowed_origins(
        os.environ.get("GS_DOT_ALLOWED_ORIGINS")
    )

    async def broadcast(message: dict) -> None:
        for send in list(app.state.clients):
            with contextlib.suppress(Exception):
                await send(message)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        """Origin allowlist + Bearer key for /api/*; /health and the UI stay open."""
        if request.url.path.startswith("/api/"):
            if not auth.origin_allowed(request.headers.get("origin"), app.state.allowed_origins):
                return JSONResponse(status_code=403, content={"error": "origin not allowed"})
            if not auth.matches(app.state.access_key, auth.bearer_key(request.headers.get("authorization"))):
                return JSONResponse(
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                    content={"error": "missing or invalid access key"},
                )
        return await call_next(request)

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True}

    @app.post(auth.PROOF_PATH)
    async def proof(request: Request) -> JSONResponse:
        """Prove we hold the key before any client sends it (S2, L5).

        Unauthenticated and outside ``/api/*``; the Origin allowlist still
        applies when the caller sends an ``Origin`` header.
        """
        if not auth.origin_allowed(request.headers.get("origin"), app.state.allowed_origins):
            return JSONResponse(status_code=403, content={"error": "origin not allowed"})
        try:
            body = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"error": "invalid JSON body"})
        nonce = body.get("nonce") if isinstance(body, dict) else None
        if not isinstance(nonce, str) or not auth.NONCE_MIN_CHARS <= len(nonce) <= auth.NONCE_MAX_CHARS:
            return JSONResponse(
                status_code=400,
                content={
                    "error": "nonce must be a string of "
                    f"{auth.NONCE_MIN_CHARS} to {auth.NONCE_MAX_CHARS} characters"
                },
            )
        return JSONResponse(
            {"algorithm": "hmac-sha256", "proof": auth.proof_response(app.state.access_key, nonce)}
        )

    @app.get("/api/status")
    async def status() -> JSONResponse:
        return JSONResponse(app.state.engines.status())

    @app.get("/api/models")
    async def models() -> JSONResponse:
        translator = app.state.engines.translator
        payload: dict = {"current": getattr(translator, "current", None), "models": []}
        try:
            payload["models"] = await translator.list_models()
            current = await translator.current_model()
            if current:
                payload["current"] = current
        except TranslationError as exc:
            payload["error"] = str(exc)
        return JSONResponse(payload)

    @app.get("/api/settings")
    async def get_settings() -> JSONResponse:
        return JSONResponse(app.state.store.as_dict())

    @app.put("/api/settings")
    async def put_settings(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"error": "invalid JSON body"})
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"error": "settings must be a JSON object"})
        unknown = sorted(set(body) - ALLOWED_KEYS)
        if unknown:
            return JSONResponse(status_code=400, content={"error": f"unknown setting(s): {', '.join(unknown)}"})

        saved: SettingsStore = app.state.store
        translator = app.state.engines.translator
        changes = {key: body[key] for key in body if key in ALLOWED_KEYS}
        try:
            validate_changes(changes)
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"error": str(exc)})

        if "translatorModel" in changes:
            value = changes["translatorModel"]
            if value is not None:
                try:
                    models_available = await translator.list_models()
                except TranslationError as exc:
                    return JSONResponse(status_code=502, content={"error": f"translator unavailable: {exc}"})
                if not any(f"{model.get('provider')}/{model.get('id')}" == value for model in models_available):
                    return JSONResponse(status_code=400, content={"error": f"model not available: {value}"})
                provider, _, model_id = value.partition("/")
                try:
                    await translator.set_model(provider, model_id)
                except TranslationError as exc:
                    return JSONResponse(status_code=502, content={"error": str(exc)})
            else:
                try:
                    await translator.reset_model()
                except TranslationError as exc:
                    return JSONResponse(status_code=502, content={"error": str(exc)})

        if changes:
            try:
                saved.update(changes)
            except ValueError as exc:
                return JSONResponse(status_code=400, content={"error": str(exc)})

        payload = saved.as_dict()
        await broadcast({"type": "settings", **payload})
        return JSONResponse(payload)

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        if not auth.origin_allowed(ws.headers.get("origin"), app.state.allowed_origins):
            await ws.accept()
            await ws.close(code=auth.CLOSE_FORBIDDEN_ORIGIN)
            return
        await ws.accept()
        # Nothing is sent -- not even the status hello -- before the client
        # proves it has the key (S2).
        if not await _authenticated(ws, app.state.access_key, app.state.hello_timeout):
            await ws.close(code=auth.CLOSE_UNAUTHORIZED)
            return
        engines: Engines = app.state.engines
        send_lock = asyncio.Lock()

        async def send(msg: dict) -> None:
            async with send_lock:
                await ws.send_text(json.dumps(msg, ensure_ascii=False))

        app.state.clients.add(send)
        saved: SettingsStore = app.state.store
        session = ListeningSession(
            settings=settings,
            stt=engines.stt,
            translator=engines.translator,
            send=send,
            stt_status=lambda: engines.stt_status,
            profile=saved.profile,
            answer_lang=saved.answer_lang,
        )

        async def credentials_changed() -> None:
            # New credentials only matter once the engine restarts; it waits for idle work.
            await engines.restart_translator()

        accounts = Accounts(
            client=app.state.auth_client,
            home=app.state.engine_home,
            lock=app.state.auth_lock,
            send=send,
            on_credentials_changed=credentials_changed,
        )
        await send({"type": "hello", **engines.status()})
        try:
            while True:
                message = await ws.receive()
                if message["type"] == "websocket.disconnect":
                    break
                if (data := message.get("bytes")) is not None:
                    if len(data) <= MAX_FRAME_BYTES:
                        session.handle_audio(data)
                elif (text := message.get("text")) is not None:
                    try:
                        msg = json.loads(text)
                    except json.JSONDecodeError:
                        await send({"type": "error", "message": "invalid JSON"})
                        continue
                    if isinstance(msg, dict):
                        kind = msg.get("type")
                        if not isinstance(kind, str):
                            # R3-003: a list/object/number is a bad message, never a
                            # dropped client (and never a crash in the dispatch below).
                            await send({"type": "error", "message": "message 'type' must be a string"})
                            continue
                        if kind in AUTH_MESSAGES:
                            await accounts.handle(msg)
                        elif kind in ("stop", "pause"):
                            # Both flush and wait for pending work; keep receiving meanwhile.
                            asyncio.create_task(session.handle_control(msg))
                        else:
                            await session.handle_control(msg)
        except WebSocketDisconnect:
            pass
        finally:
            app.state.clients.discard(send)
            await accounts.close()
            await session.close()

    if WEB_DIR.is_dir():
        app.mount("/", RevalidatedStaticFiles(directory=WEB_DIR, html=True), name="web")

    return app


app = create_app()


def run() -> None:
    import uvicorn

    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    run()
