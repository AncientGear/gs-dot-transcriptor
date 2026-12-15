"""End-to-end smoke test: stream a raw PCM16 16 kHz mono file to /ws.

    ffmpeg -i speech.wav -ac 1 -ar 16000 -f s16le speech.pcm
    python scripts/ws_smoke.py speech.pcm --url ws://127.0.0.1:4318/ws --target es
    python scripts/ws_smoke.py speech.pcm --realtime    # 1x, like a live source

The daemon needs its access key (S2): the script reads it from the daemon's key
file (``<config dir>/token``) unless ``--token`` or ``--token-file`` is given, and
sends the required ``{"type":"hello","token":…}`` first.

Prints the live partial line in place, every provisional line and committed
segment with its lag behind the audio it came from, and every translation with
its lag behind the segment it belongs to. Exits after "stop" settles, printing
a summary.
"""

import argparse
import asyncio
import json
import os
import time
from pathlib import Path

import websockets  # installed with uvicorn[standard]
from websockets.exceptions import ConnectionClosed

CHUNK = 3200  # 100 ms of PCM16 at 16 kHz
CLEAR = "\r" + " " * 150 + "\r"


def default_token_file() -> Path:
    """``<GS_DOT_CONFIG_DIR or $XDG_CONFIG_HOME/gs-dot>/token``, like the daemon."""
    override = os.environ.get("GS_DOT_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser() / "token"
    base = os.environ.get("XDG_CONFIG_HOME", "").strip() or str(Path.home() / ".config")
    return Path(base).expanduser() / "gs-dot" / "token"


def read_token(path: Path) -> str:
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise SystemExit(f"no pude leer la clave de acceso en {path}: {exc}") from exc
    if not token:
        raise SystemExit(f"la clave de acceso en {path} está vacía")
    return token


def resolve_token(args) -> str:
    if args.token.strip():
        return args.token.strip()
    return read_token(Path(args.token_file).expanduser() if args.token_file.strip() else default_token_file())


def stamp(seconds: float) -> str:
    return f"[{seconds:5.1f}s]"


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("pcm", help="raw PCM16 LE, mono, 16 kHz")
    ap.add_argument("--url", default="ws://127.0.0.1:4318/ws")
    ap.add_argument("--target", default="es", choices=["es", "en"])
    ap.add_argument("--source", default="auto", choices=["auto", "es", "en"])
    ap.add_argument("--speed", type=float, default=4.0, help="audio speed when not --realtime")
    ap.add_argument("--realtime", action="store_true", help="send audio at 1x, like a live source")
    ap.add_argument("--token", default="", help="access key (default: read the daemon's token file)")
    ap.add_argument(
        "--token-file",
        default="",
        help="key file (default: <GS_DOT_CONFIG_DIR or $XDG_CONFIG_HOME/gs-dot>/token)",
    )
    args = ap.parse_args()
    token = resolve_token(args)

    speed = 1.0 if args.realtime else args.speed
    with open(args.pcm, "rb") as handle:
        data = handle.read()
    data += bytes(16000 * 2)  # 1 s of trailing silence so the tail gets flushed

    t0 = time.monotonic()
    heard_at = {}  # line id -> wall time the line's audio had been played
    segment_end = {}  # line id -> end offset in the audio
    first_partial = None
    partial_live = False
    stats = {"segments": 0, "translations": 0}
    provisional_lags: list[float] = []
    segment_lags: list[float] = []
    translation_lags: list[float] = []

    def clear_live():
        nonlocal partial_live
        if partial_live:
            print(CLEAR, end="")
            partial_live = False

    def show_live(text: str) -> None:
        nonlocal partial_live
        print(f"{CLEAR}{stamp(time.monotonic() - t0)} ~ {text[:130]}", end="", flush=True)
        partial_live = True

    async with websockets.connect(args.url, max_size=None) as ws:
        await ws.send(json.dumps({"type": "hello", "token": token}))
        try:
            hello = json.loads(await ws.recv())
        except ConnectionClosed as exc:
            code = exc.rcvd.code if exc.rcvd else None
            if code in (4401, 4403):
                raise SystemExit(
                    f"el daemon cerró la conexión con {code}: "
                    + ("clave de acceso incorrecta o ausente" if code == 4401 else "origen no permitido")
                ) from exc
            raise SystemExit(f"el daemon cerró la conexión antes del hello: {exc}") from exc
        stt = hello.get("stt", {})
        model = (hello.get("translator") or {}).get("model") or {}
        print(
            f"hello: stt={stt.get('name')} ({stt.get('status')}) "
            f"translator={hello.get('translator', {}).get('status')} "
            f"model={model.get('provider')}/{model.get('id')}"
        )
        if stt.get("status") != "ready":
            print(f"! transcription is '{stt.get('status')}': the server will refuse to start")
        await ws.send(json.dumps({"type": "start", "targetLang": args.target, "sourceLang": args.source}))

        async def pump() -> None:
            for i in range(0, len(data), CHUNK):
                await ws.send(data[i : i + CHUNK])
                await asyncio.sleep(0.1 / speed)
            await ws.send(json.dumps({"type": "stop"}))

        sender = asyncio.create_task(pump())
        async for raw in ws:
            msg = json.loads(raw)
            kind = msg["type"]
            now = time.monotonic() - t0
            if kind == "partial":
                if first_partial is None:
                    first_partial = now
                text = " ".join(part for part in (msg.get("stable"), msg.get("text")) if part)
                show_live(text)
            elif kind == "provisional":
                clear_live()
                lag = time.monotonic() - (t0 + msg["end"] / speed)
                provisional_lags.append(lag)
                print(f"{stamp(now)} PRV {msg['id']} ({msg['lang']}) lag={lag:+.2f}s: {msg['text']}")
            elif kind == "segment":
                clear_live()
                stats["segments"] += 1
                segment_end[msg["id"]] = msg["end"]
                # The audio at offset ``end`` went out at t0 + end/speed.
                heard_at[msg["id"]] = t0 + msg["end"] / speed
                lag = time.monotonic() - heard_at[msg["id"]]
                segment_lags.append(lag)
                print(
                    f"{stamp(now)} SEG {msg['id']} ({msg['lang']}) audio_end={msg['end']:.2f}s "
                    f"lag={lag:+.2f}s: {msg['text']}"
                )
            elif kind in ("translation", "translation_delta"):
                ids = msg.get("ids") or [msg.get("id")]
                if kind == "translation_delta":
                    print(f"\r{stamp(now)} TR  {ids} …", end="", flush=True)
                    partial_live = True
                    continue
                clear_live()
                stats["translations"] += 1
                lag = time.monotonic() - heard_at.get(ids[-1], time.monotonic())
                translation_lags.append(lag)
                print(f"{stamp(now)} TR  {ids} (+{lag:.2f}s): {msg['text']}")
            elif kind in ("state", "error", "config"):
                clear_live()
                print(f"{stamp(now)} {json.dumps(msg, ensure_ascii=False)}")
                if kind == "error" and msg.get("code"):
                    sender.cancel()
                    print("! start refused by the server (see the error above)")
                    return
                if msg.get("state") == "idle":
                    break
        await sender

    clear_live()
    total = time.monotonic() - t0
    print(f"\nsummary: audio {len(data) / 32000:.1f}s at {speed:g}x, wall {total:.1f}s")
    if first_partial is None:
        print("  first partial: none")
    else:
        print(f"  first partial: {first_partial:.2f}s after start")
    print(f"  segments: {stats['segments']}   translations: {stats['translations']}")
    for label, lags in (
        ("provisional lag", provisional_lags),
        ("segment lag", segment_lags),
        ("translation lag", translation_lags),
    ):
        if lags:
            print(f"  {label}: mean {sum(lags) / len(lags):+.2f}s  worst {max(lags):+.2f}s")


if __name__ == "__main__":
    asyncio.run(main())
