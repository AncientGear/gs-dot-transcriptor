"""Runtime configuration, read once from environment variables."""

from __future__ import annotations

import os
import shlex
from dataclasses import dataclass, field

SUPPORTED_LANGS = {"en": "English", "es": "Spanish"}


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

    # Translation through Gentle Shell (Pi) in RPC mode
    translator: str = field(default_factory=lambda: _env("TRANSLATOR", "pi"))  # pi | none
    translator_cmd: tuple[str, ...] = field(
        default_factory=lambda: tuple(shlex.split(_env("TRANSLATOR_CMD", "gentle-shell --")))
    )
    translator_model: str = field(default_factory=lambda: _env("TRANSLATOR_MODEL", ""))
    translator_timeout_s: float = field(default_factory=lambda: _env_float("TRANSLATOR_TIMEOUT_S", 45.0))
    translator_reset_every: int = field(default_factory=lambda: _env_int("TRANSLATOR_RESET_EVERY", 25))

    # Segmentation of the incoming audio stream
    max_segment_s: float = field(default_factory=lambda: _env_float("MAX_SEGMENT_S", 12.0))
    min_silence_ms: int = field(default_factory=lambda: _env_int("MIN_SILENCE_MS", 600))


settings = Settings()
