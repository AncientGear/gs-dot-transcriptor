from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Protocol

OnDelta = Callable[[str], Awaitable[None]]


class TranslationError(RuntimeError):
    pass


class Translator(Protocol):
    name: str

    async def start(self) -> None: ...

    async def close(self) -> None: ...

    async def translate(
        self,
        text: str,
        *,
        target_lang: str,
        source_lang: str | None,
        context: list[str],
        on_delta: OnDelta | None = None,
    ) -> str: ...


class NoopTranslator:
    name = "none"

    async def start(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def translate(self, text, *, target_lang, source_lang, context, on_delta=None) -> str:
        return ""
