"""Transcription through the OpenAI audio API (needs OPENAI_API_KEY).

The API has no word timings, so streaming falls back to ``synth_words``: the
partial text still streams, but the window can only be trimmed approximately.
For real-time use prefer the local model.
"""

from __future__ import annotations

import io
import wave

import httpx
import numpy as np

from .base import Transcript

_LANG_NAMES = {"english": "en", "spanish": "es"}


def to_wav(audio: np.ndarray, sample_rate: int = 16_000) -> bytes:
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


class OpenAISpeechToText:
    def __init__(self, *, api_key: str, model: str) -> None:
        if not api_key:
            raise ValueError("STT_PROVIDER=openai needs OPENAI_API_KEY")
        self.name = f"openai:{model}"
        self._model = model
        self._client = httpx.Client(
            base_url="https://api.openai.com/v1",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=60,
        )

    def load(self) -> None:
        return None

    def transcribe(self, audio: np.ndarray, language: str | None = None) -> Transcript:
        # whisper-1 reports the detected language only in verbose_json; the
        # gpt-4o-transcribe family only supports json.
        response_format = "verbose_json" if self._model == "whisper-1" else "json"
        data = {"model": self._model, "response_format": response_format}
        if language:
            data["language"] = language
        resp = self._client.post(
            "/audio/transcriptions",
            data=data,
            files={"file": ("segment.wav", to_wav(audio), "audio/wav")},
        )
        resp.raise_for_status()
        body = resp.json()
        detected = body.get("language")
        if detected:
            detected = _LANG_NAMES.get(detected.lower(), detected.lower()[:2])
        return Transcript(text=(body.get("text") or "").strip(), language=language or detected)

    def transcribe_words(
        self,
        audio: np.ndarray,
        *,
        language: str | None = None,
        initial_prompt: str | None = None,
    ) -> Transcript:
        # No word timings and no prompt support: plain text, the session estimates.
        return self.transcribe(audio, language)

    def transcribe_final(
        self,
        audio: np.ndarray,
        *,
        language: str | None = None,
        initial_prompt: str | None = None,
    ) -> Transcript:
        # The API offers no beam/temperature control: the second pass is the same
        # call over the whole line, which is already much better than a window.
        return self.transcribe(audio, language)
