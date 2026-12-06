"""HTTP + WebSocket entry point. Serves the web UI, the settings/models API and /ws."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import SUPPORTED_LANGS, settings
from .session import ListeningSession
from .store import ALLOWED_KEYS, SettingsStore
from .stt import create_stt
from .translate import create_translator
from .translate.base import TranslationError

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("gs-dot")

WEB_DIR = Path(os.environ.get("WEB_DIR", Path(__file__).resolve().parents[2] / "web"))
MAX_FRAME_BYTES = 256 * 1024  # ~8 s of 16 kHz PCM16; the browser sends ~100 ms chunks


class Engines:
    """Shared, slow-to-start engines, warmed up in the background."""

    def __init__(self, store: SettingsStore | None = None) -> None:
        self.store = store
        # The saved choice wins; TRANSLATOR_MODEL is only the initial default (S4).
        saved = store.translator_model if store is not None else None
        initial = saved if saved is not None else (settings.translator_model or None)
        self.stt = create_stt(settings)
        self.translator = create_translator(settings, model=initial)
        self.stt_status = "loading"
        self.translator_status = "starting"
        self.errors: dict[str, str] = {}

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


def create_app(
    *,
    engines_factory: Callable[[SettingsStore], Engines] = Engines,
    store: SettingsStore | None = None,
) -> FastAPI:
    """Build the app; tests inject a fake engine factory and a throw-away store."""

    @asynccontextmanager
    async def lifespan(instance: FastAPI):
        saved = store if store is not None else SettingsStore()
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

    app = FastAPI(title="gs-dot-transcriptor", lifespan=lifespan)
    app.state.engines = None
    app.state.store = store
    app.state.clients = set()

    async def broadcast(message: dict) -> None:
        for send in list(app.state.clients):
            with contextlib.suppress(Exception):
                await send(message)

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True}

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
        if "translatorModel" in body:
            value = body["translatorModel"]
            if value is not None and not isinstance(value, str):
                return JSONResponse(
                    status_code=400, content={"error": "translatorModel must be 'provider/id' or null"}
                )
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
            try:
                saved.update({"translatorModel": value})
            except ValueError as exc:
                return JSONResponse(status_code=400, content={"error": str(exc)})

        payload = saved.as_dict()
        await broadcast({"type": "settings", **payload})
        return JSONResponse(payload)

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        await ws.accept()
        engines: Engines = app.state.engines
        send_lock = asyncio.Lock()

        async def send(msg: dict) -> None:
            async with send_lock:
                await ws.send_text(json.dumps(msg, ensure_ascii=False))

        app.state.clients.add(send)
        session = ListeningSession(
            settings=settings,
            stt=engines.stt,
            translator=engines.translator,
            send=send,
            stt_status=lambda: engines.stt_status,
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
                        if msg.get("type") in ("stop", "pause"):
                            # Both flush and wait for pending work; keep receiving meanwhile.
                            asyncio.create_task(session.handle_control(msg))
                        else:
                            await session.handle_control(msg)
        except WebSocketDisconnect:
            pass
        finally:
            app.state.clients.discard(send)
            await session.close()

    if WEB_DIR.is_dir():
        app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")

    return app


app = create_app()


def run() -> None:
    import uvicorn

    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    run()
