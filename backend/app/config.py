"""Runtime configuration, read once from environment variables."""

from __future__ import annotations

import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path

SUPPORTED_LANGS = {"en": "English", "es": "Spanish"}
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_AUTH_HELPER = str(REPO_ROOT / "auth-helper" / "src" / "cli.js")


def _env(name: str, default: str) -> str:
    value = os.environ.get(name, "").strip()
    return value or default


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env(name, str(default)))
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _env_float_alias(primary: str, alias: str, default: float) -> float:
    """Read ``primary``, falling back to the older name ``alias`` (MAX_SEGMENT_S)."""
    value = os.environ.get(primary, "").strip()
    if value:
        return _env_float(primary, default)
    return _env_float(alias, default)


@dataclass(frozen=True)
class Settings:
    host: str = field(default_factory=lambda: _env("GS_DOT_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: _env_int("GS_DOT_PORT", 4318))

    # Speech to text
    stt_provider: str = field(default_factory=lambda: _env("STT_PROVIDER", "local"))  # local | openai
    whisper_model: str = field(default_factory=lambda: _env("WHISPER_MODEL", "small"))
    whisper_device: str = field(default_factory=lambda: _env("WHISPER_DEVICE", "auto"))  # auto | cpu | cuda
    whisper_compute_type: str = field(default_factory=lambda: _env("WHISPER_COMPUTE_TYPE", "default"))
    openai_api_key: str = field(default_factory=lambda: _env("OPENAI_API_KEY", ""))
    openai_stt_model: str = field(default_factory=lambda: _env("OPENAI_STT_MODEL", "gpt-4o-transcribe"))

    # Streaming transcription (LocalAgreement over a rolling window, plus one
    # final pass per closed line).
    stream_interval_s: float = field(default_factory=lambda: _env_float("STREAM_INTERVAL_S", 0.6))
    # S4: no live pass on less than ~1 s of new speech (short windows hallucinate).
    min_pass_audio_s: float = field(default_factory=lambda: _env_float("MIN_PASS_AUDIO_S", 1.0))
    max_window_s: float = field(
        default_factory=lambda: _env_float_alias("MAX_WINDOW_S", "MAX_SEGMENT_S", 15.0)
    )

    # Translation through Gentle Shell (Pi) in RPC mode
    translator: str = field(default_factory=lambda: _env("TRANSLATOR", "pi"))  # pi | none
    translator_cmd: tuple[str, ...] = field(
        default_factory=lambda: tuple(shlex.split(_env("TRANSLATOR_CMD", "gentle-shell --")))
    )
    # Private engine home (S3): unset = the user's own Gentle Shell home.
    engine_home: str = field(default_factory=lambda: _env("GS_DOT_ENGINE_HOME", ""))
    translator_model: str = field(default_factory=lambda: _env("TRANSLATOR_MODEL", ""))
    translator_timeout_s: float = field(default_factory=lambda: _env_float("TRANSLATOR_TIMEOUT_S", 45.0))
    translator_reset_every: int = field(default_factory=lambda: _env_int("TRANSLATOR_RESET_EVERY", 25))

    # Voice activity: silence that flushes the committed tail
    min_silence_ms: int = field(default_factory=lambda: _env_int("MIN_SILENCE_MS", 600))

    # Sign-in helper («Cuentas», S3): a Node CLI speaking JSONL over stdin/stdout.
    auth_helper_cmd: tuple[str, ...] = field(
        default_factory=lambda: tuple(shlex.split(_env("GS_DOT_AUTH_CMD", f"node {DEFAULT_AUTH_HELPER}")))
    )
    # Path or module specifier of the Pi SDK the helper imports (empty = the helper's own node_modules).
    auth_helper_sdk: str = field(default_factory=lambda: _env("GS_DOT_PI_SDK", ""))
    auth_login_timeout_s: float = field(default_factory=lambda: _env_float("GS_DOT_AUTH_TIMEOUT_S", 600.0))
    auth_list_timeout_s: float = field(default_factory=lambda: _env_float("GS_DOT_AUTH_LIST_TIMEOUT_S", 60.0))


settings = Settings()
