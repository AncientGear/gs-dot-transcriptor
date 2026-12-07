"""Review findings R3-001 / R4-001: closing the socket during a sign-in must
never leave the shared lock held nor abort the engine restart."""

import asyncio

from app.accounts import Accounts


class FakeLogin:
    def __init__(self, result: dict, gate: asyncio.Event | None = None):
        self.result = result
        self.gate = gate or asyncio.Event()
        self.cancelled = False

    async def wait(self) -> dict:
        await self.gate.wait()
        return {"ok": False, "error": "cancelado"} if self.cancelled else self.result

    async def cancel(self) -> None:
        self.cancelled = True
        self.gate.set()


class FakeClient:
    def __init__(self, login: FakeLogin):
        self.login = login

    async def start_login(self, provider_id, method, on_event):
        return self.login

    async def list_providers(self):
        return []


def make(login, on_changed, sent):
    async def send(msg):
        sent.append(msg)

    lock = asyncio.Lock()
    acc = Accounts(client=FakeClient(login), home=None, lock=lock, send=send, on_credentials_changed=on_changed)
    return acc, lock


async def test_close_right_after_start_releases_the_lock():
    async def changed():
        pass

    acc, lock = make(FakeLogin({"ok": True}), changed, [])
    await acc.handle({"type": "auth_login", "providerId": "x", "method": "api_key"})
    assert lock.locked()
    await acc.close()  # before the supervise task ever ran
    for _ in range(20):
        await asyncio.sleep(0)
    assert not lock.locked()


async def test_close_during_the_restart_lets_the_restart_finish():
    started, release, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def changed():
        started.set()
        await release.wait()
        finished.set()

    gate = asyncio.Event()
    acc, lock = make(FakeLogin({"ok": True}, gate), changed, [])
    await acc.handle({"type": "auth_login", "providerId": "x", "method": "api_key"})
    gate.set()  # credentials written
    await asyncio.wait_for(started.wait(), 1)
    await acc.close()  # socket goes away while the engine restarts
    release.set()
    await asyncio.wait_for(finished.wait(), 1)
    for _ in range(20):
        await asyncio.sleep(0)
    assert not lock.locked()


async def test_nothing_is_sent_after_close():
    sent: list = []

    async def changed():
        pass

    acc, _ = make(FakeLogin({"ok": True}), changed, sent)
    await acc.handle({"type": "auth_login", "providerId": "x", "method": "api_key"})
    await acc.close()
    n = len(sent)
    for _ in range(20):
        await asyncio.sleep(0)
    assert len(sent) == n
