"""LocalWhisper: one model load under concurrency, and word-level transcripts."""

import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

import app.stt.cuda_libs as cuda_libs
from app.stt.local_whisper import LocalWhisper, resolve_compute_type
from app.streaming import Word


def test_compute_type_follows_the_device():
    assert resolve_compute_type("cuda", "default") == "int8_float16"
    assert resolve_compute_type("auto", "default") == "int8_float16"
    assert resolve_compute_type("cpu", "default") == "int8"
    assert resolve_compute_type("cpu", "float32") == "float32"


def test_concurrent_load_builds_the_model_once(monkeypatch):
    import faster_whisper

    created = []

    class FakeModel:
        def __init__(self, *args, **kwargs):
            created.append(kwargs)
            time.sleep(0.1)  # a slow load is exactly what makes two callers race

        def transcribe(self, audio, **kwargs):
            return [], SimpleNamespace(language=kwargs.get("language") or "en")

    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeModel)
    stt = LocalWhisper(model="small", device="cpu", compute_type="default")

    threads = [threading.Thread(target=stt.load) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
        assert not thread.is_alive()

    assert len(created) == 1
    assert created[0]["compute_type"] == "int8"


def test_transcribe_words_returns_word_times_and_prompt(monkeypatch):
    import faster_whisper

    seen = {}

    class FakeModel:
        def __init__(self, *args, **kwargs):
            pass

        def transcribe(self, audio, **kwargs):
            seen.update(kwargs)
            segment = SimpleNamespace(
                text=" hola mundo",
                words=[
                    SimpleNamespace(word=" hola", start=0.1, end=0.4),
                    SimpleNamespace(word=" mundo", start=0.4, end=0.8),
                ],
            )
            return [segment], SimpleNamespace(language="es")

    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeModel)
    stt = LocalWhisper(model="small", device="cpu", compute_type="int8")
    stt.load()
    result = stt.transcribe_words(np.zeros(16_000, dtype=np.float32), language=None, initial_prompt="before")
    assert seen["initial_prompt"] == "before"
    assert seen["word_timestamps"] is True
    assert result.text == "hola mundo"
    assert result.language == "es"
    assert [(w.text, w.start, w.end) for w in result.words] == [
        ("hola", 0.1, 0.4),
        ("mundo", 0.4, 0.8),
    ]


def test_cuda_preload_skips_missing_packages(monkeypatch):
    monkeypatch.setattr(cuda_libs, "_preloaded", False)

    def missing(name):
        raise ImportError(name)

    monkeypatch.setattr(cuda_libs.importlib, "import_module", missing)
    assert cuda_libs.preload_cuda_libraries() is False


def test_cuda_preload_reads_namespace_package_paths(monkeypatch, tmp_path):
    # nvidia.cublas.lib / nvidia.cudnn.lib are namespace packages: they have
    # __path__ and no __file__, so the loader must not rely on __file__.
    library = tmp_path / "libcublas.so.12"
    library.write_bytes(b"")
    fake = SimpleNamespace(__path__=[str(tmp_path)])
    loaded = []

    monkeypatch.setattr(cuda_libs, "_preloaded", False)
    monkeypatch.setattr(cuda_libs.importlib, "import_module", lambda name: fake)
    monkeypatch.setattr(cuda_libs.ctypes, "CDLL", lambda path, mode=None: loaded.append((path, mode)))
    assert cuda_libs.preload_cuda_libraries() is True
    assert [path for path, _ in loaded] == [str(library)]
    assert all(mode == cuda_libs.ctypes.RTLD_GLOBAL for _, mode in loaded)


def test_transcript_words_default_to_empty():
    from app.stt.base import Transcript

    assert Transcript(text="hi", language="en").words == []
    assert isinstance(Word("hi", 0.0, 0.1), Word)
