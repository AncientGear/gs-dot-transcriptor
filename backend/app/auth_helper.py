"""Sign-in through Pi's ``ModelRuntime``, in a small Node helper process (S3).

Pi's RPC mode has no login command: ``/login`` is terminal-only. So accounts are
changed the same way Gentle Dot does it: a helper process uses the SDK
(``ModelRuntime.create({authPath, modelsPath})``) and we relay its interaction
callbacks, because only the engine's own ``auth.json`` matters afterwards.

The helper speaks JSONL on stdin/stdout (``auth-helper/src/cli.js``):

* commands in: ``{"cmd":"list"}``, ``{"cmd":"login","providerId":…,"method":…}``,
  ``{"cmd":"answer","id":…,"value":…}``, ``{"cmd":"logout","providerId":…}``,
  ``{"cmd":"cancel"}``;
* events out: ``{"type":"auth_url"|"device_code"|"prompt"|"progress"}`` and a
  final ``{"type":"done","ok":…,"error"?:…}`` (``list`` answers with
  ``{"type":"providers","providers":[…]}` first).

Nothing secret is logged here: prompt answers and tokens never reach a log line,
only the provider id, the method and the prompt id/secret flag do.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path

from .engine_home import EngineHome

log = logging.getLogger("gs-dot")

_STREAM_LIMIT = 1024 * 1024  # a long auth URL plus JSON framing
KILL_GRACE_S = 2.0
DEFAULT_LOGIN_TIMEOUT_S = 600.0  # ten minutes, as in the spec
DEFAULT_LIST_TIMEOUT_S = 60.0


class AuthHelperError(RuntimeError):
    """The helper could not be started, or it failed/closed without answering."""


class AuthHelper:
    """One helper process: JSONL commands in, JSONL events out."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        auth_path: Path,
        models_path: Path,
        sdk: str = "",
        env: dict[str, str] | None = None,
    ) -> None:
        self._command = list(command)
        self._auth_path = auth_path
        self._models_path = models_path
        self._sdk = sdk
        self._env = env
        self._proc: asyncio.subprocess.Process | None = None
        self._stderr: asyncio.Task | None = None

    def argv(self) -> list[str]:
        argv = [
            *self._command,
            "--auth-path",
            str(self._auth_path),
            "--models-path",
            str(self._models_path),
        ]
        if self._sdk:
            argv += ["--sdk", self._sdk]
        return argv

    async def start(self) -> None:
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self.argv(),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=_STREAM_LIMIT,
                env=self._env,
            )
        except FileNotFoundError as exc:
            raise AuthHelperError(
                f"no encuentro el ayudante de cuentas ({self._command[0]!r}); "
                "instalá Node 22 y daselo a GS_DOT_AUTH_CMD"
            ) from exc
        except OSError as exc:
            raise AuthHelperError(f"no pude ejecutar el ayudante de cuentas: {exc}") from exc
        self._stderr = asyncio.create_task(self._drain_stderr())

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def send(self, message: dict) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise AuthHelperError("el ayudante de cuentas no está corriendo")
        try:
            proc.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
            await proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise AuthHelperError("el ayudante de cuentas cerró su entrada") from exc

    async def read(self, timeout: float) -> dict | None:
        """The next event, or ``None`` when stdout closed."""
        proc = self._proc
        if proc is None or proc.stdout is None:
            raise AuthHelperError("el ayudante de cuentas no está corriendo")
        try:
            line = await asyncio.wait_for(proc.stdout.readline(), timeout=timeout)
        except TimeoutError as exc:
            raise AuthHelperError(f"el ayudante de cuentas no contestó en {timeout:.0f}s") from exc
        line = line.rstrip(b"\r\n")
        if not line:
            return None
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise AuthHelperError("el ayudante de cuentas escribió algo que no es JSON") from exc
        if not isinstance(event, dict):
            raise AuthHelperError("el ayudante de cuentas escribió un evento inválido")
        return event

    async def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=KILL_GRACE_S)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                with contextlib.suppress(Exception):
                    await proc.wait()
        if self._stderr is not None:
            self._stderr.cancel()
            self._stderr = None

    async def _drain_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        with contextlib.suppress(Exception):
            while line := await proc.stderr.readline():
                log.debug("auth helper: %s", line.decode("utf-8", "replace").rstrip())


EventCallback = Callable[[dict], Awaitable[None]]


class Login:
    """A running sign-in: relays helper events, answers prompts, ends once."""

    def __init__(
        self,
        helper: AuthHelper,
        *,
        provider_id: str,
        method: str,
        on_event: EventCallback,
        timeout_s: float,
    ) -> None:
        self.provider_id = provider_id
        self.method = method
        self._helper = helper
        self._on_event = on_event
        self._timeout_s = timeout_s
        self._prompts: set[int] = set()
        self._cancelled = False
        self._result = asyncio.get_running_loop().create_future()
        self._task: asyncio.Task | None = None

    # -- lifecycle --------------------------------------------------------

    async def start(self) -> None:
        try:
            await self._helper.start()
            await self._helper.send({"cmd": "login", "providerId": self.provider_id, "method": self.method})
        except BaseException:
            # A helper that dies before the command arrives must not be left running
            # (it would hold the engine home and never answer); close it, then fail.
            await self._helper.close()
            raise
        self._task = asyncio.create_task(self._run())

    @property
    def finished(self) -> bool:
        return self._result.done()

    async def wait(self) -> dict:
        """The final ``done`` payload (``{"ok": bool, "error"?: str}``)."""
        return await self._result

    async def cancel(self) -> None:
        """Kill the helper; the result becomes a cancellation if it was not done yet.

        The process is closed first (which is also reaped), so a cancelled reader
        can never leave it half-dead; the task is cancelled afterwards only in
        case it is stuck relaying an event.
        """
        task, self._task = self._task, None
        self._cancelled = True  # so the reader's EOF is reported as a cancellation
        await self._helper.close()
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._settle({"ok": False, "error": "cancelado"})

    async def answer(self, prompt_id: int, value: str) -> None:
        if prompt_id not in self._prompts:
            raise AuthHelperError(f"no hay un pedido pendiente con id {prompt_id}")
        self._prompts.discard(prompt_id)
        await self._helper.send({"cmd": "answer", "id": prompt_id, "value": value})

    # -- internals --------------------------------------------------------

    async def _run(self) -> None:
        try:
            async with asyncio.timeout(self._timeout_s):
                while True:
                    event = await self._helper.read(timeout=self._timeout_s)
                    if event is None:
                        self._settle(self._cancelled_payload("el ayudante de cuentas terminó sin avisar"))
                        return
                    if event.get("type") == "done":
                        self._settle(_done_payload(event))
                        return
                    if event.get("type") == "prompt" and isinstance(event.get("id"), int):
                        self._prompts.add(event["id"])
                    try:
                        await self._on_event(event)
                    except Exception:
                        log.exception("no pude reenviar un evento de cuentas")
        except TimeoutError:
            self._settle({"ok": False, "error": "tiempo agotado esperando el inicio de sesión"})
        except asyncio.CancelledError:
            self._settle(self._cancelled_payload("cancelado"))
            raise
        except AuthHelperError as exc:
            self._settle({"ok": False, "error": str(exc)})
        finally:
            await self._helper.close()

    def _cancelled_payload(self, otherwise: str) -> dict:
        return {"ok": False, "error": "cancelado" if self._cancelled else otherwise}

    def _settle(self, payload: dict) -> None:
        if not self._result.done():
            self._result.set_result(payload)


def _done_payload(event: dict) -> dict:
    payload = {"ok": bool(event.get("ok"))}
    error = event.get("error")
    if error:
        payload["error"] = str(error)
    return payload


class AuthClient:
    """The daemon's view of the helper: one process per operation, on this engine home."""

    def __init__(
        self,
        *,
        command: Sequence[str],
        home: EngineHome,
        sdk: str = "",
        login_timeout_s: float = DEFAULT_LOGIN_TIMEOUT_S,
        list_timeout_s: float = DEFAULT_LIST_TIMEOUT_S,
        env: dict[str, str] | None = None,
    ) -> None:
        self.home = home
        self._command = list(command)
        self._sdk = sdk
        self._login_timeout_s = login_timeout_s
        self._list_timeout_s = list_timeout_s
        self._env = env

    def _paths(self) -> tuple[Path, Path]:
        auth_path, models_path = self.home.auth_path, self.home.models_path
        if auth_path is None or models_path is None:
            raise AuthHelperError(
                "no pude ubicar el home del motor: definí GS_DOT_ENGINE_HOME o PI_CODING_AGENT_DIR"
            )
        return auth_path, models_path

    def _helper(self) -> AuthHelper:
        # The SDK's credential store creates the agent home (0700) when it writes;
        # listing only reads, so it never creates the user's home.
        auth_path, models_path = self._paths()
        return AuthHelper(
            self._command,
            auth_path=auth_path,
            models_path=models_path,
            sdk=self._sdk,
            env=self._env,
        )

    async def list_providers(self) -> list[dict]:
        helper = self._helper()
        await helper.start()
        try:
            await helper.send({"cmd": "list"})
            while True:
                event = await helper.read(timeout=self._list_timeout_s)
                if event is None:
                    raise AuthHelperError("el ayudante de cuentas terminó sin listar los proveedores")
                if event.get("type") == "providers":
                    providers = event.get("providers")
                    if not isinstance(providers, list):
                        raise AuthHelperError("el ayudante de cuentas devolvió una lista inválida")
                    return [item for item in providers if isinstance(item, dict) and item.get("id")]
                if event.get("type") == "done":
                    payload = _done_payload(event)
                    raise AuthHelperError(payload.get("error") or "el ayudante de cuentas no pudo listar")
        finally:
            await helper.close()

    async def logout(self, provider_id: str) -> None:
        helper = self._helper()
        await helper.start()
        try:
            await helper.send({"cmd": "logout", "providerId": provider_id})
            while True:
                event = await helper.read(timeout=self._list_timeout_s)
                if event is None:
                    raise AuthHelperError("el ayudante de cuentas terminó sin cerrar la sesión")
                if event.get("type") == "done":
                    payload = _done_payload(event)
                    if not payload["ok"]:
                        raise AuthHelperError(payload.get("error") or "no se pudo cerrar la sesión")
                    return
        finally:
            await helper.close()

    async def start_login(self, provider_id: str, method: str, on_event: EventCallback) -> Login:
        login = Login(
            self._helper(),
            provider_id=provider_id,
            method=method,
            on_event=on_event,
            timeout_s=self._login_timeout_s,
        )
        await login.start()
        return login
