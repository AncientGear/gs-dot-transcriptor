"""Translators. TRANSLATOR=pi uses Gentle Shell/Pi in RPC mode; none disables it."""

from __future__ import annotations

from pathlib import Path

from ..config import Settings
from ..engine_home import home_conflict, home_env, with_home_flag
from .base import NoopTranslator, Translator


def create_translator(settings: Settings, *, model: str | None = None) -> Translator:
    """``model`` wins when given (the saved settings choice); otherwise TRANSLATOR_MODEL."""
    if settings.translator == "none":
        return NoopTranslator()
    if settings.translator == "pi":
        from .pi_rpc import PiRpcTranslator

        chosen = model if model is not None else (settings.translator_model or None)
        # A private engine home (S3, F1) is both a flag of the known wrappers and
        # an environment variable every Pi-based wrapper inherits. Host mode is
        # untouched (both are empty), so claude-bridge keeps working.
        home = str(Path(settings.engine_home).expanduser()) if settings.engine_home.strip() else None
        refusal = home_conflict(settings.translator_cmd, home)
        return PiRpcTranslator(
            command=settings.translator_cmd if refusal else with_home_flag(settings.translator_cmd, home),
            env=home_env(home),
            refusal=refusal,
            model=chosen,
            timeout_s=settings.translator_timeout_s,
            reset_every=settings.translator_reset_every,
        )
    raise ValueError(f"Unknown TRANSLATOR={settings.translator!r} (use 'pi' or 'none')")


__all__ = ["Translator", "create_translator"]
