"""HTTP + WebSocket entry point. Serves the web UI and the /ws stream."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import SUPPORTED_LANGS, settings
from .session import ListeningSession
from .stt import create_stt
from .translate import create_translator

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("gs-dot")

WEB_DIR = Path(os.environ.get("WEB_DIR", Path(__file__).resolve().parents[2] / "web"))
MAX_FRAME_BYTES = 256 * 1024  # ~8 s of 16 kHz PCM16; the browser sends ~100 ms chunks


class Engines:
    """Shared, slow-to-start engines, warmed up in the background."""

    def __init__(self) -> None:
        self.stt = create_stt(settings)
        self.translator = create_translator(settings)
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
        return {
            "stt": {"name": self.stt.name, "status": self.stt_status},
            "translator": {"name": self.translator.name, "status": self.translator_status},
            "languages": SUPPORTED_LANGS,
            "errors": self.errors,
        }


@asynccontextmanager
async def lifespan(app: FastAPI):
    engines = Engines()
    app.state.engines = engines
    warm = asyncio.create_task(engines.warm_up())
    try:
        yield
    finally:
        warm.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await warm
        await engines.translator.close()


app = FastAPI(title="gs-dot-transcriptor", lifespan=lifespan)


@app.get("/health")
async def health() -> dict:
    return {"ok": True}


@app.get("/api/status")
async def status() -> JSONResponse:
    return JSONResponse(app.state.engines.status())


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    engines: Engines = app.state.engines
    send_lock = asyncio.Lock()

    async def send(msg: dict) -> None:
        async with send_lock:
            await ws.send_text(json.dumps(msg, ensure_ascii=False))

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
        await session.close()


if WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")


def run() -> None:
    import uvicorn

    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    run()
