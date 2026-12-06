"""End-to-end smoke test: stream a raw PCM16 16 kHz mono file to /ws.

    ffmpeg -i speech.wav -ac 1 -ar 16000 -f s16le speech.pcm
    python scripts/ws_smoke.py speech.pcm --url ws://127.0.0.1:4318/ws --target es
    python scripts/ws_smoke.py speech.pcm --realtime    # 1x, like a live source

Prints the live partial line in place, every committed segment with its lag
behind the audio it came from, and every translation with its lag behind the
segment it belongs to. Exits after "stop" settles, printing a summary.
"""

import argparse
import asyncio
import json
import time

import websockets  # installed with uvicorn[standard]

CHUNK = 3200  # 100 ms of PCM16 at 16 kHz
CLEAR = "\r" + " " * 150 + "\r"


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
    args = ap.parse_args()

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
        hello = json.loads(await ws.recv())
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
    for label, lags in (("segment lag", segment_lags), ("translation lag", translation_lags)):
        if lags:
            print(f"  {label}: mean {sum(lags) / len(lags):+.2f}s  worst {max(lags):+.2f}s")


if __name__ == "__main__":
    asyncio.run(main())
