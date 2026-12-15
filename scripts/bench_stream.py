"""Streaming transcription benchmark: WER and lag of the committed lines.

Runs the real daemon with transcription only (``TRANSLATOR=none``), streams two
fixed clips through ``/ws`` at 1x like a live source, and measures the two things
that matter for the two-pass pipeline (odd/tasks/transcription-quality.md, S5):

* **WER** of the joined ``segment`` texts against the reference transcript
  (lowercase, punctuation stripped keeping áéíóúüñ, word-level Levenshtein — L2);
* **lag** of every committed line: when it arrived minus when its audio had been
  played (``arrival - (audio_start + end)``) — the final ``segment`` lag and the
  *visible* lag, when the line first appeared (``provisional`` or ``segment``, S7).

Clips are prepared once into a cache dir (default ``~/.cache/gs-dot-bench``,
``--cache-dir`` or ``$GS_DOT_BENCH_CACHE`` to override):

* **en** — whisper's ``tests/jfk.flac`` (11 s), reference = its known transcript;
* **es** — the first 8 rows of PolyAI/minds14 ``es-ES``/``train`` (~101 s, 8 kHz
  phone audio), converted to 16 kHz mono, joined with 0.8 s of silence;
  reference = the joined ``transcription`` fields.

Usage::

    .venv/bin/python scripts/bench_stream.py                  # small, both clips
    .venv/bin/python scripts/bench_stream.py --model medium --langs es
    .venv/bin/python scripts/bench_stream.py --offline         # + whole-file WER
    .venv/bin/python scripts/bench_stream.py --refresh         # re-download clips

Every process it starts is stopped before it exits; the daemon's log stays in
``<cache>/daemon.log``. Never uses port 4318 (the app may be listening there).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import websockets
from websockets.exceptions import ConnectionClosed, InvalidStatus

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_RATE = 16_000
CHUNK_SAMPLES = 3200  # 100 ms of PCM16 at 16 kHz, like the browser and ws_smoke
TRAILING_SILENCE_S = 1.0  # so the tail of the last line gets flushed
JOIN_SILENCE_S = 0.8  # between MINDS-14 clips
FIRST_BENCH_PORT = 4480
DEFAULT_CACHE = Path(os.environ.get("GS_DOT_BENCH_CACHE", "") or Path.home() / ".cache" / "gs-dot-bench")

JFK_URL = "https://github.com/openai/whisper/raw/main/tests/jfk.flac"
JFK_REFERENCE = (
    "And so my fellow Americans, ask not what your country can do for you, "
    "ask what you can do for your country."
)
MINDS_URL = (
    "https://datasets-server.huggingface.co/rows"
    "?dataset=PolyAI/minds14&config=es-ES&split=train&offset=0&length=8"
)

# English first: it is the short clip, so a broken setup fails fast.
LANGS = {"en": "jfk.flac", "es": "minds14-es-ES-8"}
OTHER_LANG = {"en": "es", "es": "en"}


# ---------------------------------------------------------------- scoring
_PUNCT = re.compile(r"[^0-9a-záéíóúüñ]+")


def words(text: str) -> list[str]:
    """Comparison form from L2: lowercase, punctuation stripped, accents kept."""
    return [word for word in _PUNCT.sub(" ", text.lower()).split() if word]


def wer(reference: str, hypothesis: str) -> float:
    """Word-level Levenshtein distance over the reference length."""
    ref, hyp = words(reference), words(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    previous = list(range(len(hyp) + 1))
    for i, ref_word in enumerate(ref, start=1):
        current = [i]
        for j, hyp_word in enumerate(hyp, start=1):
            cost = 0 if ref_word == hyp_word else 1
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost))
        previous = current
    return previous[-1] / len(ref)


# ---------------------------------------------------------------- clips
def fetch(url: str, target: Path, *, refresh: bool = False) -> Path:
    """Download ``url`` to ``target`` once (MINDS-14 audio URLs are signed: right away)."""
    if target.exists() and target.stat().st_size and not refresh:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    with urllib.request.urlopen(url, timeout=120) as response, open(partial, "wb") as handle:
        shutil.copyfileobj(response, handle)
    partial.replace(target)
    return target


def to_pcm16(source: Path) -> bytes:
    """Any audio file -> 16 kHz mono PCM16 LE, exactly what the browser streams."""
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(source), "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"],
        capture_output=True,
        check=True,
    )
    return result.stdout


def silence(seconds: float) -> bytes:
    return bytes(int(seconds * SAMPLE_RATE) * 2)


def prepare_english(cache: Path, *, refresh: bool = False) -> tuple[bytes, str]:
    raw = fetch(JFK_URL, cache / "jfk.flac", refresh=refresh)
    return to_pcm16(raw), JFK_REFERENCE


def prepare_spanish(cache: Path, *, refresh: bool = False) -> tuple[bytes, str]:
    rows_path = cache / "minds14-es-ES-rows.json"
    data = json.loads(fetch(MINDS_URL, rows_path, refresh=refresh).read_bytes())
    audio: list[bytes] = []
    references: list[str] = []
    for index, row in enumerate(data["rows"]):
        record = row["row"]
        references.append(record["transcription"].strip())
        # The signed ``src`` expires, so the download cannot be deferred to a later run.
        clip = fetch(record["audio"][0]["src"], cache / f"minds14-es-{index}.wav")
        audio.append(to_pcm16(clip))
    joined = silence(JOIN_SILENCE_S).join(audio)
    return joined, " ".join(references)


PREPARE = {"en": prepare_english, "es": prepare_spanish}


def load_clip(cache: Path, lang: str, *, refresh: bool = False) -> tuple[bytes, str]:
    pcm_path = cache / f"{lang}.pcm"
    text_path = cache / f"{lang}.reference.txt"
    if refresh or not pcm_path.exists() or not text_path.exists():
        pcm, reference = PREPARE[lang](cache, refresh=refresh)
        pcm_path.write_bytes(pcm)
        text_path.write_text(reference + "\n", encoding="utf-8")
    return pcm_path.read_bytes(), text_path.read_text(encoding="utf-8").strip()


# ---------------------------------------------------------------- daemon
def free_port() -> int:
    for port in range(FIRST_BENCH_PORT, FIRST_BENCH_PORT + 50):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise SystemExit(f"no free port in {FIRST_BENCH_PORT}-{FIRST_BENCH_PORT + 49}")


def http_ok(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            return response.status == 200
    except OSError:
        return False


class Daemon:
    """The real daemon (``python -m app.main``) on a throwaway config dir."""

    def __init__(self, *, python: Path, model: str, device: str, cache: Path, verbose: bool = False) -> None:
        self.python = python
        self.model = model
        self.device = device
        self.port = free_port()
        self.config_dir = Path(tempfile.mkdtemp(prefix="gs-dot-bench-"))
        self.log_path = cache / "daemon.log"
        self.verbose = verbose
        self.process: subprocess.Popen | None = None
        self.token = ""

    @property
    def url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/ws"

    def start(self) -> None:
        env = os.environ.copy()
        env.update(
            {
                "GS_DOT_PORT": str(self.port),
                "GS_DOT_CONFIG_DIR": str(self.config_dir),
                "TRANSLATOR": "none",
                "WHISPER_MODEL": self.model,
                "WHISPER_DEVICE": self.device,
                "GS_DOT_VPS": "1",  # never print the access key (it lands in this log)
                "LOG_LEVEL": "DEBUG" if self.verbose else "INFO",
            }
        )
        env.pop("GS_DOT_ENGINE_HOME", None)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        log = open(self.log_path, "wb")
        self.process = subprocess.Popen(
            [str(self.python), "-m", "app.main"],
            cwd=str(REPO_ROOT / "backend"),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,  # own process group, so stopping takes the whole tree
        )
        log.close()

    def read_token(self, timeout: float) -> str:
        path = self.config_dir / "token"
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._check_alive()
            try:
                token = path.read_text(encoding="utf-8").strip()
            except OSError:
                token = ""
            if token:
                self.token = token
                return token
            time.sleep(0.1)
        raise SystemExit(f"el daemon no creó la clave en {path} (ver {self.log_path})")

    def _check_alive(self) -> None:
        if self.process is not None and self.process.poll() is not None:
            raise SystemExit(f"el daemon terminó (código {self.process.returncode}); ver {self.log_path}")

    async def wait_ready(self, timeout: float = 300.0) -> None:
        """Wait for the HTTP endpoint and for the model to report itself ready."""
        self.read_token(30.0)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._check_alive()
            if not http_ok(f"http://127.0.0.1:{self.port}/health"):
                await asyncio.sleep(0.5)
                continue
            status = await self._stt_status()
            if status == "ready":
                return
            if status == "error":
                raise SystemExit(f"el modelo no cargó; ver {self.log_path}")
            await asyncio.sleep(1.0)
        raise SystemExit(f"el modelo no estuvo listo en {timeout:.0f}s; ver {self.log_path}")

    async def _stt_status(self) -> str:
        try:
            async with websockets.connect(self.url, max_size=None) as ws:
                await ws.send(json.dumps({"type": "hello", "token": self.token}))
                hello = json.loads(await ws.recv())
        except (OSError, ConnectionClosed, InvalidStatus):
            return "loading"
        return (hello.get("stt") or {}).get("status", "loading")

    def stop(self) -> None:
        if self.process is None:
            return
        if self.process.poll() is not None:
            return
        self.process.terminate()  # SIGTERM to the session leader: uvicorn shuts down cleanly
        try:
            self.process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=10)

    def cleanup(self) -> None:
        self.stop()
        shutil.rmtree(self.config_dir, ignore_errors=True)


# ---------------------------------------------------------------- streaming
async def stream(url: str, token: str, pcm: bytes, *, source_lang: str) -> dict:
    """Stream one clip at 1x and return its committed segments with their lag."""
    data = pcm + silence(TRAILING_SILENCE_S)
    t0: list[float] = []
    segments: list[dict] = []
    shown: dict[int, float] = {}  # line id -> lag when it first appeared (provisional or segment)
    errors: list[str] = []
    partials = 0

    async with websockets.connect(url, max_size=None) as ws:
        await ws.send(json.dumps({"type": "hello", "token": token}))
        hello = json.loads(await ws.recv())
        if (hello.get("stt") or {}).get("status") != "ready":
            raise SystemExit(f"transcription is '{hello.get('stt', {}).get('status')}', cannot stream")
        await ws.send(
            json.dumps(
                {
                    "type": "start",
                    "targetLang": OTHER_LANG[source_lang],
                    "sourceLang": source_lang,
                }
            )
        )

        async def pump() -> None:
            start = time.monotonic()
            t0.append(start)
            sent = 0
            for index in range(0, len(data), CHUNK_SAMPLES * 2):
                await ws.send(data[index : index + CHUNK_SAMPLES * 2])
                sent += len(data[index : index + CHUNK_SAMPLES * 2]) // 2
                target = start + sent / SAMPLE_RATE  # absolute 1x deadline: no drift
                await asyncio.sleep(max(0.0, target - time.monotonic()))
            await ws.send(json.dumps({"type": "stop"}))

        sender = asyncio.create_task(pump())
        try:
            async for raw in ws:
                msg = json.loads(raw)
                kind = msg.get("type")
                now = time.monotonic()
                if kind == "provisional":
                    heard_at = (t0[0] if t0 else now) + float(msg["end"])
                    shown.setdefault(msg["id"], now - heard_at)
                elif kind == "segment":
                    # The audio at offset ``end`` had been played at t0 + end (1x).
                    heard_at = (t0[0] if t0 else now) + float(msg["end"])
                    shown.setdefault(msg["id"], now - heard_at)
                    segments.append(
                        {
                            "id": msg["id"],
                            "text": msg["text"],
                            "end": float(msg["end"]),
                            "lag": now - heard_at,
                            "shown_lag": shown[msg["id"]],
                        }
                    )
                elif kind == "partial":
                    partials += 1
                elif kind == "error":
                    errors.append(msg.get("message") or json.dumps(msg, ensure_ascii=False))
                    if msg.get("code"):
                        sender.cancel()
                        raise SystemExit(f"el daemon rechazó el start: {msg.get('code')} {msg.get('message')}")
                elif kind == "state" and msg.get("state") == "idle":
                    break
        finally:
            with contextlib.suppress(asyncio.CancelledError, ConnectionClosed):
                await sender
    wall = time.monotonic() - (t0[0] if t0 else time.monotonic())
    return {
        "segments": segments,
        "partials": partials,
        "errors": errors,
        "audio_s": len(pcm) / 2 / SAMPLE_RATE,
        "wall_s": wall,
    }


async def offline(pcm: bytes, reference: str, *, model: str, device: str) -> dict:
    """Whole-file WER with the same model, for reference (L2's offline row)."""
    import numpy as np

    backend = str(REPO_ROOT / "backend")
    if backend not in sys.path:
        sys.path.insert(0, backend)
    from app.stt.cuda_libs import preload_cuda_libraries  # pip CUDA libs before CTranslate2 (L1)
    from faster_whisper import WhisperModel

    if device != "cpu":
        preload_cuda_libraries()
    audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    compute_type = "int8" if device == "cpu" else "int8_float16"
    loaded = WhisperModel(model, device=device, compute_type=compute_type)
    out: dict[str, float | str] = {}
    for label, beam in (("greedy", 1), ("beam5", 5)):
        started = time.monotonic()
        chunks, _info = loaded.transcribe(audio, beam_size=beam, vad_filter=True)
        text = " ".join(chunk.text.strip() for chunk in chunks).strip()
        out[label] = wer(reference, text)
        out[f"{label}_s"] = time.monotonic() - started
    return out


def report(lang: str, result: dict, reference: str, off: dict | None) -> dict:
    text = " ".join(segment["text"] for segment in result["segments"]).strip()
    lags = [segment["lag"] for segment in result["segments"]]
    shown = [segment["shown_lag"] for segment in result["segments"]]
    row = {
        "lang": lang,
        "segments": len(result["segments"]),
        "wer": wer(reference, text),
        "lag_mean": sum(lags) / len(lags) if lags else None,
        "lag_max": max(lags) if lags else None,
        "shown_mean": sum(shown) / len(shown) if shown else None,
        "shown_max": max(shown) if shown else None,
        "audio_s": result["audio_s"],
        "wall_s": result["wall_s"],
        "text": text,
        "offline": off,
    }
    print(
        f"[{lang}] audio {row['audio_s']:.1f}s (pared {row['wall_s']:.1f}s), "
        f"{row['segments']} segmentos, WER {row['wer'] * 100:.1f} %"
    )
    if lags:
        print(f"[{lang}] lag: media {row['lag_mean']:+.2f}s  peor {row['lag_max']:+.2f}s")
        print(f"[{lang}] lags: " + " ".join(f"{lag:.1f}" for lag in lags))
        print(f"[{lang}] lag visible (provisional): media {row['shown_mean']:+.2f}s  peor {row['shown_max']:+.2f}s")
    else:
        print(f"[{lang}] lag: sin segmentos")
    if off is not None:
        print(
            f"[{lang}] offline: WER {off['greedy'] * 100:.1f} % (greedy {off['greedy_s']:.2f}s) / "
            f"{off['beam5'] * 100:.1f} % (beam5 {off['beam5_s']:.2f}s)"
        )
    print(f"[{lang}] texto: {row['text']}")
    return row


def summary(rows: list[dict], *, model: str, device: str) -> None:
    print("\n== resumen ==")
    print(f"modelo={model} device={device}")
    print(f"{'lang':<5}{'segs':>5}{'WER':>8}{'lag med':>9}{'lag max':>9}{'vis med':>9}{'vis max':>9}   offline")
    for row in rows:
        mean = f"{row['lag_mean']:.2f}s" if row["lag_mean"] is not None else "—"
        worst = f"{row['lag_max']:.2f}s" if row["lag_max"] is not None else "—"
        vis = f"{row['shown_mean']:.2f}s" if row["shown_mean"] is not None else "—"
        vis_max = f"{row['shown_max']:.2f}s" if row["shown_max"] is not None else "—"
        off = "—"
        if row["offline"]:
            off = f"{row['offline']['greedy'] * 100:.1f}% / {row['offline']['beam5'] * 100:.1f}%"
        print(f"{row['lang']:<5}{row['segments']:>5}{row['wer'] * 100:>7.1f}%{mean:>9}{worst:>9}{vis:>9}{vis_max:>9}   {off}")


async def run(args) -> None:
    cache = Path(args.cache_dir).expanduser()
    cache.mkdir(parents=True, exist_ok=True)
    clips = {lang: load_clip(cache, lang, refresh=args.refresh) for lang in args.langs}
    print(f"cache {cache}")
    for lang, (pcm, _reference) in clips.items():
        print(f"  {lang}: {len(pcm) / 2 / SAMPLE_RATE:.1f}s de audio")

    if args.url:
        await _measure(args, clips, args.url, _given_token(args))
        return
    python = Path(args.python).expanduser() if args.python else REPO_ROOT / ".venv" / "bin" / "python"
    if not python.exists():
        python = Path(sys.executable)
    daemon = Daemon(python=python, model=args.model, device=args.device, cache=cache, verbose=args.verbose)
    print(f"daemon: {python} -m app.main  (puerto {daemon.port}, {args.model}/{args.device})")
    daemon.start()
    try:
        await daemon.wait_ready(args.ready_timeout)
        print(f"daemon listo (log {daemon.log_path})")
        await _measure(args, clips, daemon.url, daemon.token)
    finally:
        daemon.cleanup()


def _given_token(args) -> str:
    if args.token.strip():
        return args.token.strip()
    if args.token_file.strip():
        return Path(args.token_file).expanduser().read_text(encoding="utf-8").strip()
    raise SystemExit("--url necesita --token o --token-file")


async def _measure(args, clips: dict[str, tuple[bytes, str]], url: str, token: str) -> None:
    rows = []
    for lang, (pcm, reference) in clips.items():
        print(f"\n--- {lang}: streaming 1x ---")
        result = await stream(url, token, pcm, source_lang=lang)
        off = None
        if args.offline:
            print(f"--- {lang}: offline ---")
            off = await offline(pcm, reference, model=args.model, device=args.device)
        rows.append(report(lang, result, reference, off))
    summary(rows, model=args.model, device=args.device)


def main() -> None:
    ap = argparse.ArgumentParser(description="WER y latencia de las líneas confirmadas, a 1x, contra el daemon real.")
    ap.add_argument("--model", default="small", help="modelo de Whisper (default small)")
    ap.add_argument("--device", default="cuda", choices=["cuda", "cpu"], help="default cuda")
    ap.add_argument("--langs", nargs="+", default=["en", "es"], choices=sorted(LANGS), help="clips a medir")
    ap.add_argument("--cache-dir", default=str(DEFAULT_CACHE), help=f"default {DEFAULT_CACHE}")
    ap.add_argument("--offline", action="store_true", help="además, WER offline de todo el archivo")
    ap.add_argument("--refresh", action="store_true", help="volver a descargar los clips")
    ap.add_argument("--python", default="", help="intérprete del daemon (default <repo>/.venv/bin/python)")
    ap.add_argument("--ready-timeout", type=float, default=300.0, help="espera máxima a que el modelo cargue")
    ap.add_argument("--url", default="", help="usar un daemon ya corriendo en vez de arrancar uno")
    ap.add_argument("--token", default="", help="clave de acceso para --url")
    ap.add_argument("--token-file", default="", help="archivo de clave para --url")
    ap.add_argument("--verbose", action="store_true", help="LOG_LEVEL=DEBUG en el daemon")
    args = ap.parse_args()
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
