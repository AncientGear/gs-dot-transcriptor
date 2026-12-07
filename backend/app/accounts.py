"""The «Cuentas» protocol for one WebSocket client (S3).

Client -> server: ``auth_list``, ``auth_login {providerId, method}``,
``auth_answer {id, value}``, ``auth_cancel``, ``auth_logout {providerId}``.
Server -> client: ``auth_providers``, ``auth_event {kind, …}``, ``auth_done {ok,
error?}``. Misuse (an answer with no sign-in, an empty answer) is an ``error``
with scope ``auth`` instead of a fake ``auth_done``.

Rules from the spec:

* only authenticated clients get here: the caller runs this after the T1 hello;
* one sign-in at a time, across every client (the engine and its ``auth.json``
  are shared), so a second attempt is refused with ``auth_done {ok:false}``;
* the sign-in events go only to the client that started it; ``auth_providers``
  is re-listed for everyone, because the state is shared;
* secrets never reach the logs: answers are forwarded, never logged.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from .auth_helper import AuthClient, AuthHelperError, Login
from .engine_home import EngineHome

log = logging.getLogger("gs-dot")

# Event kinds the dot knows how to render; anything else is forwarded as progress.
EVENT_KINDS = {"auth_url", "device_code", "prompt", "progress"}


# Sign-in tasks that outlive their socket: they still own the shared lock and may be
# restarting the engine with credentials already saved, so they are never cancelled.
_DETACHED: set[asyncio.Task] = set()


class Accounts:
    """One client's «Cuentas» state: a sign-in at most, and the messages around it."""

    def __init__(
        self,
        *,
        client: AuthClient,
        home: EngineHome,
        lock: asyncio.Lock,
        send,
        on_credentials_changed,
    ) -> None:
        self._client = client
        self._home = home
        self._lock = lock
        self._send = send
        self._on_credentials_changed = on_credentials_changed
        self._login: Login | None = None
        self._task: asyncio.Task | None = None
        self._closed = False

    # -- protocol ---------------------------------------------------------

    async def handle(self, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "auth_list":
            await self._list()
        elif kind == "auth_login":
            await self._start(msg.get("providerId"), msg.get("method"))
        elif kind == "auth_answer":
            await self._answer(msg.get("id"), msg.get("value"))
        elif kind == "auth_cancel":
            await self._cancel()
        elif kind == "auth_logout":
            await self._logout(msg.get("providerId"))
        else:  # pragma: no cover - callers dispatch on the known names
            await self._misuse(f"mensaje de cuentas desconocido: {kind}")

    async def close(self) -> None:
        """The socket is gone: kill the helper of a sign-in this client started.

        The supervising task is never cancelled (R3-001/R4-001): it alone releases
        the shared lock, and after a successful sign-in it may be restarting the
        engine with credentials that are already saved. It finishes on its own,
        detached, and sends nothing to the closed socket.
        """
        self._closed = True
        login = self._login
        if login is not None:
            await login.cancel()
        task = self._task
        if task is not None and not task.done():
            _DETACHED.add(task)
            task.add_done_callback(_DETACHED.discard)

    # -- commands ---------------------------------------------------------

    async def _list(self) -> None:
        if self._closed:
            return
        try:
            providers = await self._client.list_providers()
        except AuthHelperError as exc:
            log.warning("no pude listar las cuentas: %s", exc)
            await self._send(self._providers_payload([], error=str(exc)))
            return
        await self._send(self._providers_payload(providers))

    async def _start(self, provider_id: object, method: object) -> None:
        if not isinstance(provider_id, str) or not provider_id or not isinstance(method, str) or not method:
            await self._misuse("auth_login necesita providerId y method")
            return
        if self._login is not None:
            await self._finish({"ok": False, "error": "ya hay un inicio de sesión en curso"})
            return
        if self._lock.locked():
            await self._finish({"ok": False, "error": "ya hay un inicio de sesión en curso en el dot"})
            return
        await self._lock.acquire()
        try:
            login = await self._client.start_login(provider_id, method, self._relay)
        except AuthHelperError as exc:
            self._lock.release()
            await self._finish({"ok": False, "error": str(exc)})
            return
        # repr: a provider id is client input and must not be able to forge a log line (R1-001).
        log.info("cuentas: inicio de sesión de %r con %r", provider_id, method)
        self._login = login
        self._task = asyncio.create_task(self._supervise(login))

    async def _answer(self, prompt_id: object, value: object) -> None:
        if self._login is None:
            await self._misuse("no hay un inicio de sesión en curso")
            return
        if not isinstance(prompt_id, int) or not isinstance(value, str):
            await self._misuse("auth_answer necesita id numérico y value de texto")
            return
        if not value.strip():
            await self._misuse("la respuesta está vacía")
            return
        try:
            await self._login.answer(prompt_id, value)
        except AuthHelperError as exc:
            await self._misuse(str(exc))
        else:
            # Never log the value: only which prompt was answered.
            log.info("cuentas: respuesta enviada al pedido %s", prompt_id)

    async def _cancel(self) -> None:
        login = self._login
        if login is None:
            await self._misuse("no hay un inicio de sesión en curso")
            return
        log.info("cuentas: inicio de sesión cancelado")
        await login.cancel()

    async def _logout(self, provider_id: object) -> None:
        if not isinstance(provider_id, str) or not provider_id:
            await self._misuse("auth_logout necesita providerId")
            return
        if self._lock.locked():
            await self._finish({"ok": False, "error": "esperá a que termine el inicio de sesión en curso"})
            return
        try:
            await self._client.logout(provider_id)
        except AuthHelperError as exc:
            await self._finish({"ok": False, "error": str(exc)})
            return
        log.info("cuentas: sesión cerrada para %r", provider_id)  # repr, as in _start (R1-001)
        await self._credentials_changed({"ok": True})

    # -- internals --------------------------------------------------------

    async def _supervise(self, login: Login) -> None:
        try:
            result = await login.wait()
            if result.get("ok"):
                await self._credentials_changed(result)
            else:
                await self._finish(result)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("el inicio de sesión falló de forma inesperada")
            await self._finish({"ok": False, "error": str(exc)})
        finally:
            self._login = None
            self._task = None
            if self._lock.locked():
                self._lock.release()

    async def _credentials_changed(self, result: dict) -> None:
        """After a real change: restart the engine when idle, answer, then show the new state."""
        with contextlib.suppress(Exception):
            # Shielded: whatever happens to this task, the engine restart runs to the end.
            await asyncio.shield(self._on_credentials_changed())
        await self._finish(result)
        await self._list()

    async def _finish(self, result: dict) -> None:
        if self._closed:
            return
        await self._send({"type": "auth_done", **result})

    async def _relay(self, event: dict) -> None:
        kind = event.get("type")
        payload = {"type": "auth_event", "kind": kind if kind in EVENT_KINDS else "progress"}
        if payload["kind"] == "auth_url":
            payload["url"] = str(event.get("url") or "")
            if event.get("instructions"):
                payload["instructions"] = str(event["instructions"])
        elif payload["kind"] == "device_code":
            payload["code"] = str(event.get("code") or event.get("userCode") or "")
            payload["url"] = str(event.get("url") or event.get("verificationUri") or "")
        elif payload["kind"] == "prompt":
            payload["id"] = event.get("id")
            payload["message"] = str(event.get("message") or "")
            payload["secret"] = bool(event.get("secret"))
            if event.get("input"):
                payload["input"] = str(event["input"])
            options = event.get("options")
            if isinstance(options, list):
                payload["options"] = [
                    {"id": str(option.get("id")), "label": str(option.get("label") or option.get("id"))}
                    for option in options
                    if isinstance(option, dict) and option.get("id")
                ]
        else:
            payload["message"] = str(event.get("message") or "")
        await self._send(payload)

    async def _misuse(self, message: str) -> None:
        await self._send({"type": "error", "scope": "auth", "message": message})

    def _providers_payload(self, providers: list[dict], *, error: str | None = None) -> dict:
        payload = {
            "type": "auth_providers",
            "mode": self._home.mode,
            "home": str(self._home.dir) if self._home.dir is not None else None,
            "providers": providers,
        }
        if error:
            payload["error"] = error
        return payload
