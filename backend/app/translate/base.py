from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Protocol

OnDelta = Callable[[str], Awaitable[None]]


class TranslationError(RuntimeError):
    pass


class Translator(Protocol):
    name: str
    current: dict | None
    model_error: str | None

    async def start(self) -> None: ...

    async def restart(self) -> None:
        """Stop and start again so new credentials are picked up (S3)."""
        ...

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

    async def complete(self, prompt: str, *, timeout_s: float | None = None) -> str:
        """One generic completion through the same engine (interview assist, S4)."""
        ...

    async def list_models(self) -> list[dict]: ...

    async def current_model(self) -> dict | None: ...

    async def set_model(self, provider: str, model_id: str) -> dict: ...

    async def reset_model(self) -> dict | None: ...


class NoopTranslator:
    name = "none"
    current: dict | None = None
    model_error: str | None = None

    async def start(self) -> None:
        return None

    async def restart(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def translate(self, text, *, target_lang, source_lang, context, on_delta=None) -> str:
        return ""

    async def complete(self, prompt: str, *, timeout_s: float | None = None) -> str:
        return ""

    async def list_models(self) -> list[dict]:
        return []

    async def current_model(self) -> dict | None:
        return None

    async def set_model(self, provider: str, model_id: str) -> dict:
        raise TranslationError("translation is disabled (TRANSLATOR=none)")

    async def reset_model(self) -> dict | None:
        return None
