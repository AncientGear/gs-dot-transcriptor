"""End-to-end smoke test: stream a raw PCM16 16 kHz mono file to /ws.

    ffmpeg -i speech.wav -ac 1 -ar 16000 -f s16le speech.pcm
    python scripts/ws_smoke.py speech.pcm --url ws://127.0.0.1:4318/ws --target es

Prints every segment and translation, then exits after "stop" settles.
"""

import argparse
import asyncio
import json
import time

import websockets  # installed with uvicorn[standard]

CHUNK = 3200  # 100 ms


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("pcm")
    ap.add_argument("--url", default="ws://127.0.0.1:4318/ws")
    ap.add_argument("--target", default="es", choices=["es", "en"])
    ap.add_argument("--speed", type=float, default=4.0, help="faster than real time")
    args = ap.parse_args()

    data = open(args.pcm, "rb").read() + bytes(16000 * 2)  # + 1 s of silence
    t0 = time.monotonic()
    async with websockets.connect(args.url, max_size=None) as ws:
        print("hello:", json.loads(await ws.recv()))
        await ws.send(json.dumps({"type": "start", "targetLang": args.target, "sourceLang": "auto"}))

        async def pump():
            for i in range(0, len(data), CHUNK):
                await ws.send(data[i : i + CHUNK])
                await asyncio.sleep(0.1 / args.speed)
            await ws.send(json.dumps({"type": "stop"}))

        sender = asyncio.create_task(pump())
        async for raw in ws:
            msg = json.loads(raw)
            stamp = f"[{time.monotonic() - t0:5.1f}s]"
            if msg["type"] == "segment":
                print(stamp, f"SEG {msg['id']} ({msg['lang']}):", msg["text"])
            elif msg["type"] == "translation":
                print(stamp, f"TR  {msg['id']} ->{msg['targetLang']}:", msg["text"])
            elif msg["type"] in ("state", "error"):
                print(stamp, msg)
                if msg.get("state") == "idle":
                    break
        await sender


if __name__ == "__main__":
    asyncio.run(main())
