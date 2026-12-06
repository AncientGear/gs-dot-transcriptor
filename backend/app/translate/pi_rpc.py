"""Translate through a long-lived Gentle Shell (Pi) RPC child process.

Same idea as Gentle Dot's daemon: start the agent engine once with
``--mode rpc``, talk JSONL over stdin/stdout, and restart it if it dies. The
engine runs with no tools, no skills, and no context files, so it behaves as a
plain model call that reuses whatever accounts/models Gentle Shell is already
signed in to.

Protocol notes (Pi docs/rpc.md):
* commands go to stdin, one JSON object per LF-terminated line;
* ``{"type":"prompt"}`` answers with a ``response`` whose
  ``data.disposition`` is ``started`` (a run follows) or ``handled``;
* text arrives as ``message_update`` / ``assistantMessageEvent.text_delta``;
* ``agent_settled`` means Pi will not continue on its own.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
from collections.abc import Sequence

from ..config import SUPPORTED_LANGS
from .base import OnDelta, TranslationError

log = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are a real-time interpreter that translates live speech transcripts. "
    "Each request gives a target language, optional earlier context, and the text to translate. "
    "Translate only the text inside <translate>; never translate or repeat the context. "
    "Preserve meaning, tone and register; fix obvious speech-recognition slips silently. "
    "If the text is already in the target language, return it unchanged. "
    "Reply with the translation only: no quotes, labels, notes or explanations."
)

_STREAM_LIMIT = 16 * 1024 * 1024  # protocol records may be large (model metadata, messages)


def build_prompt(text: str, *, target_lang: str, source_lang: str | None, context: Sequence[str]) -> str:
    target = SUPPORTED_LANGS.get(target_lang, target_lang)
    parts = [f"Target language: {target}."]
    if source_lang:
        parts.append(f"Source language (detected): {SUPPORTED_LANGS.get(source_lang, source_lang)}.")
    if context:
        joined = "\n".join(context)
        parts.append(f"<context>\n{joined}\n</context>")
    parts.append(f"<translate>\n{text}\n</translate>")
    return "\n".join(parts)


class PiRpcTranslator:
    def __init__(
        self,
        *,
        command: Sequence[str],
        model: str | None = None,
        timeout_s: float = 45.0,
        reset_every: int = 25,
        startup_timeout_s: float = 60.0,
    ) -> None:
        self.name = "pi-rpc" + (f":{model}" if model else "")
        self._command = list(command)
        self._model = model
        self._timeout_s = timeout_s
        self._startup_timeout_s = startup_timeout_s
        self._reset_every = max(1, reset_every)
        self._proc: asyncio.subprocess.Process | None = None
        self._reader: asyncio.Task | None = None
        self._stderr_task: asyncio.Task | None = None
        self._ids = itertools.count(1)
        self._responses: dict[str, asyncio.Future] = {}
        self._events: asyncio.Queue[dict] | None = None
        self._run_lock = asyncio.Lock()  # one translation at a time per engine
        self._since_reset = 0

    # -- lifecycle --------------------------------------------------------

    def _argv(self) -> list[str]:
        argv = [
            *self._command,
            "--mode",
            "rpc",
            "--no-session",
            "--no-tools",
            "--no-skills",
            "--no-context-files",
            "--thinking",
            "off",
            "--system-prompt",
            SYSTEM_PROMPT,
        ]
        if self._model:
            argv += ["--model", self._model]
        return argv

    async def start(self) -> None:
        if self._proc and self._proc.returncode is None:
            return
        argv = self._argv()
        log.info("starting translator engine: %s", " ".join(argv[: len(self._command) + 2]))
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=_STREAM_LIMIT,
            )
        except FileNotFoundError as exc:
            raise TranslationError(f"translator command not found: {self._command[0]!r}") from exc
        # Fresh queue and response map per process: a dying reader can only touch its own.
        self._events = asyncio.Queue()
        self._responses = {}
        self._since_reset = 0
        self._reader = asyncio.create_task(self._read_stdout(self._proc, self._events, self._responses))
        self._stderr_task = asyncio.create_task(self._drain_stderr(self._proc))
        # get_state proves the engine is up and answering before the first translation.
        try:
            await self._command_rpc({"type": "get_state"}, timeout=self._startup_timeout_s)
        except Exception:
            await self.close()
            raise

    async def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc and proc.returncode is None:
            with contextlib.suppress(Exception):
                proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
        for task in (self._reader, self._stderr_task):
            if task:
                task.cancel()
        _fail(self._responses, TranslationError("translator engine stopped"))

    # -- translation ------------------------------------------------------

    async def translate(
        self,
        text: str,
        *,
        target_lang: str,
        source_lang: str | None,
        context: list[str],
        on_delta: OnDelta | None = None,
    ) -> str:
        if not text.strip():
            return ""
        async with self._run_lock:
            await self._ensure_running()
            if self._since_reset >= self._reset_every:
                # --no-session still accumulates turns in memory; start fresh so cost stays flat.
                await self._command_rpc({"type": "new_session"})
                self._since_reset = 0
            prompt = build_prompt(text, target_lang=target_lang, source_lang=source_lang, context=context)
            try:
                result = await asyncio.wait_for(self._run_prompt(prompt, on_delta), timeout=self._timeout_s)
            except asyncio.TimeoutError as exc:
                with contextlib.suppress(Exception):
                    await self._command_rpc({"type": "abort"}, timeout=5)
                await self._drain_until_settled(timeout=5)
                raise TranslationError("translation timed out") from exc
            self._since_reset += 1
            return result.strip()

    async def _ensure_running(self) -> None:
        if self._proc is None or self._proc.returncode is not None:
            await self.close()
            await self.start()

    async def _run_prompt(self, prompt: str, on_delta: OnDelta | None) -> str:
        assert self._events is not None
        while not self._events.empty():  # drop stale events from an earlier run
            self._events.get_nowait()
        resp = await self._command_rpc({"type": "prompt", "message": prompt})
        if (resp.get("data") or {}).get("disposition") == "handled":
            return ""
        chunks: list[str] = []
        error: str | None = None
        while True:
            event = await self._events.get()
            kind = event.get("type")
            if kind == "engine_exit":
                raise TranslationError("translator engine exited during translation")
            if kind == "message_update":
                update = event.get("assistantMessageEvent") or {}
                if update.get("type") == "text_delta":
                    delta = update.get("delta", "")
                    chunks.append(delta)
                    if on_delta and delta:
                        await on_delta(delta)
            elif kind == "message_end":
                message = event.get("message") or {}
                if message.get("role") == "assistant" and message.get("stopReason") == "error":
                    error = message.get("errorMessage") or error or "model error"
            elif kind == "agent_settled":
                break
        if error and not chunks:
            raise TranslationError(error)
        return "".join(chunks)

    async def _drain_until_settled(self, timeout: float) -> None:
        assert self._events is not None
        with contextlib.suppress(asyncio.TimeoutError):
            async with asyncio.timeout(timeout):
                while (await self._events.get()).get("type") not in ("agent_settled", "engine_exit"):
                    pass

    # -- protocol plumbing -----------------------------------------------

    async def _command_rpc(self, command: dict, timeout: float = 30.0) -> dict:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise TranslationError("translator engine is not running")
        rid = f"gsdot-{next(self._ids)}"
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._responses[rid] = fut
        try:
            proc.stdin.write((json.dumps({"id": rid, **command}) + "\n").encode("utf-8"))
            await proc.stdin.drain()
            resp = await asyncio.wait_for(fut, timeout=timeout)
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise TranslationError("translator engine closed its input") from exc
        except asyncio.TimeoutError as exc:
            raise TranslationError(f"no answer to {command['type']} in {timeout:.0f}s") from exc
        finally:
            self._responses.pop(rid, None)
        if not resp.get("success", False):
            raise TranslationError(resp.get("error") or f"{command['type']} failed")
        return resp

    async def _read_stdout(
        self,
        proc: asyncio.subprocess.Process,
        events: asyncio.Queue[dict],
        responses: dict[str, asyncio.Future],
    ) -> None:
        assert proc.stdout is not None
        try:
            # StreamReader.readline splits on LF only, as the RPC framing requires.
            while line := await proc.stdout.readline():
                line = line.rstrip(b"\r\n")
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    log.debug("ignoring non-JSON stdout line: %r", line[:200])
                    continue
                if record.get("type") == "response":
                    fut = responses.get(record.get("id"))
                    if fut and not fut.done():
                        fut.set_result(record)
                elif record.get("type") == "extension_ui_request":
                    await self._answer_ui_request(proc, record)
                else:
                    events.put_nowait(record)
        finally:
            code = await proc.wait()
            log.warning("translator engine exited with code %s", code)
            events.put_nowait({"type": "engine_exit", "code": code})
            _fail(responses, TranslationError(f"translator engine exited ({code})"))

    async def _answer_ui_request(self, proc: asyncio.subprocess.Process, record: dict) -> None:
        # Headless: dialogs (select/confirm/input/editor) get cancelled; fire-and-forget UI is ignored.
        if record.get("method") in {"select", "confirm", "input", "editor"} and proc.stdin:
            reply = {"type": "extension_ui_response", "id": record.get("id"), "cancelled": True}
            with contextlib.suppress(Exception):
                proc.stdin.write((json.dumps(reply) + "\n").encode("utf-8"))
                await proc.stdin.drain()

    async def _drain_stderr(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stderr is not None
        while line := await proc.stderr.readline():
            log.debug("engine: %s", line.decode("utf-8", "replace").rstrip())


def _fail(responses: dict[str, asyncio.Future], exc: Exception) -> None:
    for fut in responses.values():
        if not fut.done():
            fut.set_exception(exc)
    responses.clear()
