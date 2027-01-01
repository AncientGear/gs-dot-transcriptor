"""Translate through a long-lived Gentle Shell (Pi) RPC child process.

Same idea as Gentle Dot's daemon: start the agent engine once with
``--mode rpc``, talk JSONL over stdin/stdout, and restart it if it dies. The
engine runs with no tools, no skills, and no context files, so it behaves as a
plain model call that reuses whatever accounts/models Gentle Shell is already
signed in to.

Protocol notes (Pi docs/rpc-commands.md):
* commands go to stdin, one JSON object per LF-terminated line;
* ``{"type":"prompt"}`` answers with a ``response`` whose
  ``data.disposition`` is ``started`` (a run follows) or ``handled``;
* text arrives as ``message_update`` / ``assistantMessageEvent.text_delta``;
* ``agent_settled`` means Pi will not continue on its own;
* ``get_available_models`` returns ``data.models``, ``set_model`` takes
  ``provider`` + ``modelId`` and returns the chosen model, and ``get_state``
  carries the current ``model``.

The selected model is stored by the daemon and applied through ``set_model``
right after the engine starts, so a restart (or a crash) keeps the choice, and a
model that is no longer available leaves the engine default in place with the
reason in ``model_error``.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
import os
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
_MODEL_FIELDS = ("provider", "id", "name", "contextWindow", "reasoning")


def _slim_model(model: object) -> dict | None:
    """Keep the fields the UI needs from Pi's full Model object."""
    if not isinstance(model, dict):
        return None
    slim = {key: model[key] for key in _MODEL_FIELDS if model.get(key) is not None}
    if not slim.get("provider") or not slim.get("id"):
        return None
    return slim


def split_model(value: str) -> tuple[str, str]:
    """``"provider/id"`` -> (provider, id); an id may contain slashes."""
    provider, _, model_id = value.partition("/")
    return provider, model_id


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
        env: dict[str, str] | None = None,
        refusal: str | None = None,
    ) -> None:
        self.name = "pi-rpc"
        self._command = list(command)
        self._env = dict(env or {})
        # A command that pins its own agent home (F1): starting it would ignore the
        # credentials the sign-in helper writes, so it is refused instead.
        self._refusal = refusal
        self._desired = model  # "provider/id" from the settings store or TRANSLATOR_MODEL
        self.current: dict | None = None  # last model the engine reported
        self.model_error: str | None = None  # why the saved model could not be applied
        self._engine_default: dict | None = None  # what the engine picks on its own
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
        return argv

    def child_env(self) -> dict[str, str] | None:
        """The engine's environment: the daemon's, plus a private engine home (F1).

        ``None`` (inherit unchanged) in host mode, so today's behaviour stands.
        """
        if not self._env:
            return None
        return {**os.environ, **self._env}

    async def start(self) -> None:
        if self._proc and self._proc.returncode is None:
            return
        if self._refusal:
            raise TranslationError(self._refusal)
        argv = self._argv()
        log.info("starting translator engine: %s", " ".join(argv[: len(self._command) + 2]))
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=_STREAM_LIMIT,
                env=self.child_env(),
            )
        except FileNotFoundError as exc:
            raise TranslationError(f"translator command not found: {self._command[0]!r}") from exc
        # Fresh queue and response map per process: a dying reader can only touch its own.
        self._events = asyncio.Queue()
        self._responses = {}
        self._since_reset = 0
        self._reader = asyncio.create_task(self._read_stdout(self._proc, self._events, self._responses))
        self._stderr_task = asyncio.create_task(self._drain_stderr(self._proc))
        # get_state proves the engine is up and answering before the first translation;
        # it also tells us the model the engine picks on its own.
        try:
            state = await self._command_rpc({"type": "get_state"}, timeout=self._startup_timeout_s)
            self._engine_default = _slim_model((state.get("data") or {}).get("model"))
            self.current = self._engine_default
            self.model_error = None
            if self._desired:
                provider, model_id = split_model(self._desired)
                try:
                    await self._set_model_rpc(provider, model_id)
                except TranslationError as exc:
                    # Not fatal: keep what the engine picked and say why in /api/status.
                    self.model_error = str(exc)
                    log.warning("saved translator model %s is unavailable: %s", self._desired, exc)
        except BaseException:
            # Includes cancellation mid-start: never leave a spawned child unclosed.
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

    async def restart(self) -> None:
        """Stop and start again so new credentials are read (S3).

        Takes the run lock, so a translation in progress finishes first instead
        of being cut off (the spec asks for a restart when idle).
        """
        async with self._run_lock:
            await self.close()
            await self.start()

    # -- translation / generic completion ---------------------------------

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
        prompt = build_prompt(text, target_lang=target_lang, source_lang=source_lang, context=context)
        return await self._run_engine(prompt, on_delta=on_delta, timeout_label="translation")

    async def complete(self, prompt: str, *, timeout_s: float | None = None) -> str:
        """One generic completion through the same engine and lock as translation (S4).

        Both requests serialise on ``_run_lock``; the engine handles them one at a
        time in the order the lock grants them. Assist coalesces queued lines, so
        at most one assist call can wait behind a translation.
        """
        if not prompt.strip():
            return ""
        return await self._run_engine(prompt, on_delta=None, timeout_label="completion", timeout_s=timeout_s)

    async def _run_engine(
        self, prompt: str, *, on_delta: OnDelta | None, timeout_label: str, timeout_s: float | None = None
    ) -> str:
        limit = self._timeout_s if timeout_s is None else timeout_s
        async with self._run_lock:
            await self._ensure_running()
            if self._since_reset >= self._reset_every:
                # --no-session still accumulates turns in memory; start fresh so cost stays flat.
                await self._command_rpc({"type": "new_session"})
                self._since_reset = 0
            try:
                result = await asyncio.wait_for(self._run_prompt(prompt, on_delta), timeout=limit)
            except asyncio.TimeoutError as exc:
                with contextlib.suppress(Exception):
                    await self._command_rpc({"type": "abort"}, timeout=5)
                await self._drain_until_settled(timeout=5)
                raise TranslationError(f"{timeout_label} timed out") from exc
            self._since_reset += 1
            return result.strip()

    # -- models -----------------------------------------------------------

    async def list_models(self) -> list[dict]:
        """Models the engine offers, including ``claude-bridge/*`` when configured."""
        async with self._run_lock:
            await self._ensure_running()
            return await self._fetch_models()

    async def current_model(self) -> dict | None:
        """The model the engine is using right now (``get_state``)."""
        async with self._run_lock:
            await self._ensure_running()
            resp = await self._command_rpc({"type": "get_state"})
            self.current = _slim_model((resp.get("data") or {}).get("model"))
            return self.current

    async def set_model(self, provider: str, model_id: str) -> dict:
        """Switch live. Waits for a running translation instead of interleaving."""
        async with self._run_lock:
            await self._ensure_running()
            model = await self._set_model_rpc(provider, model_id)
            self._desired = f"{provider}/{model_id}"
            self.model_error = None
            return model

    async def reset_model(self) -> dict | None:
        """Go back to the model the engine picks on its own."""
        async with self._run_lock:
            await self._ensure_running()
            self._desired = None
            self.model_error = None
            default = self._engine_default
            if not default or not default.get("provider"):
                self.current = default
                return default
            return await self._set_model_rpc(default["provider"], default["id"])

    async def _fetch_models(self) -> list[dict]:
        resp = await self._command_rpc({"type": "get_available_models"})
        raw = (resp.get("data") or {}).get("models") or []
        return [model for model in (_slim_model(item) for item in raw) if model]

    async def _set_model_rpc(self, provider: str, model_id: str) -> dict:
        resp = await self._command_rpc({"type": "set_model", "provider": provider, "modelId": model_id})
        model = _slim_model(resp.get("data")) or {"provider": provider, "id": model_id}
        self.current = model
        return model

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
        except asyncio.CancelledError:
            # close() stops and reaps the process. Awaiting a live child from a
            # cancelled reader would deadlock asyncio shutdown forever.
            events.put_nowait({"type": "engine_exit", "code": proc.returncode})
            _fail(responses, TranslationError("translator engine stopped"))
            raise
        except Exception as exc:
            log.warning("translator stdout reader failed: %s", exc)
            events.put_nowait({"type": "engine_exit", "code": proc.returncode})
            _fail(responses, TranslationError("translator stdout reader failed"))
        else:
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
