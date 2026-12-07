"""Translators. TRANSLATOR=pi uses Gentle Shell/Pi in RPC mode; none disables it."""

from __future__ import annotations

from ..config import Settings
from ..engine_home import with_home_flag
from .base import NoopTranslator, Translator


def create_translator(settings: Settings, *, model: str | None = None) -> Translator:
    """``model`` wins when given (the saved settings choice); otherwise TRANSLATOR_MODEL."""
    if settings.translator == "none":
        return NoopTranslator()
    if settings.translator == "pi":
        from .pi_rpc import PiRpcTranslator

        chosen = model if model is not None else (settings.translator_model or None)
        return PiRpcTranslator(
            # A private engine home (S3) is a flag of the wrapper; host mode is untouched.
            command=with_home_flag(settings.translator_cmd, settings.engine_home or None),
            model=chosen,
            timeout_s=settings.translator_timeout_s,
            reset_every=settings.translator_reset_every,
        )
    raise ValueError(f"Unknown TRANSLATOR={settings.translator!r} (use 'pi' or 'none')")


__all__ = ["Translator", "create_translator"]
