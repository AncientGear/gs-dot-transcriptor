"""Speech-to-text providers. Pick one with STT_PROVIDER=local|openai."""

from __future__ import annotations

from ..config import Settings
from .base import SpeechToText, Transcript


def create_stt(settings: Settings) -> SpeechToText:
    if settings.stt_provider == "openai":
        from .openai_stt import OpenAISpeechToText

        return OpenAISpeechToText(api_key=settings.openai_api_key, model=settings.openai_stt_model)
    if settings.stt_provider == "local":
        from .local_whisper import LocalWhisper

        return LocalWhisper(
            model=settings.whisper_model,
            device=settings.whisper_device,
            compute_type=settings.whisper_compute_type,
        )
    raise ValueError(f"Unknown STT_PROVIDER={settings.stt_provider!r} (use 'local' or 'openai')")


__all__ = ["SpeechToText", "Transcript", "create_stt"]
