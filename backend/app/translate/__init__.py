"""Translators. TRANSLATOR=pi uses Gentle Shell/Pi in RPC mode; none disables it."""

from __future__ import annotations

from ..config import Settings
from .base import NoopTranslator, Translator


def create_translator(settings: Settings) -> Translator:
    if settings.translator == "none":
        return NoopTranslator()
    if settings.translator == "pi":
        from .pi_rpc import PiRpcTranslator

        return PiRpcTranslator(
            command=settings.translator_cmd,
            model=settings.translator_model or None,
            timeout_s=settings.translator_timeout_s,
            reset_every=settings.translator_reset_every,
        )
    raise ValueError(f"Unknown TRANSLATOR={settings.translator!r} (use 'pi' or 'none')")


__all__ = ["Translator", "create_translator"]
