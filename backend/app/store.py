"""Persisted daemon settings, owned by the daemon (S4).

The translation model is chosen inside the dot, not with an environment
variable: the choice lives in ``${XDG_CONFIG_HOME:-~/.config}/gs-dot/settings.json``.
``GS_DOT_CONFIG_DIR`` overrides the directory (tests only).

The file is private (directory 0700, file 0600) and written atomically
(temp file + rename). A missing or corrupt file is never fatal: corrupt content
is set aside as ``settings.json.corrupt-<UTC stamp>`` and the daemon starts from
defaults. Only the known keys are kept; unknown keys are rejected on update so
nothing is ever silently stored.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
import time
from pathlib import Path

from .config import SUPPORTED_LANGS

log = logging.getLogger(__name__)

MODEL_KEY = "translatorModel"
ASSIST_MODEL_KEY = "assistModel"
PROFILE_KEY = "profile"
ANSWER_LANG_KEY = "answerLang"
MAX_PROFILE_CHARS = 20_000
ALLOWED_KEYS = frozenset({MODEL_KEY, ASSIST_MODEL_KEY, PROFILE_KEY, ANSWER_LANG_KEY})


def validate_changes(changes: dict) -> None:
    """Reject unknown keys or invalid values; never logs the profile text."""
    if not isinstance(changes, dict):
        raise ValueError("settings must be a JSON object")
    unknown = sorted(set(changes) - ALLOWED_KEYS)
    if unknown:
        raise ValueError(f"unknown setting(s): {', '.join(unknown)}")
    for key, value in changes.items():
        if key == MODEL_KEY:
            if value is not None and not (isinstance(value, str) and value.strip()):
                raise ValueError("translatorModel must be 'provider/id' or null")
        elif key == ASSIST_MODEL_KEY:
            if value is not None and not isinstance(value, str):
                raise ValueError("assistModel must be 'provider/id' or null")
        elif key == PROFILE_KEY:
            if not isinstance(value, str):
                raise ValueError("profile must be a string")
            if len(value) > MAX_PROFILE_CHARS:
                raise ValueError(f"profile must be at most {MAX_PROFILE_CHARS} characters")
        elif key == ANSWER_LANG_KEY:
            if not isinstance(value, str) or value not in SUPPORTED_LANGS:
                raise ValueError(f"answerLang must be one of: {', '.join(SUPPORTED_LANGS)}")


def config_dir() -> Path:
    """``GS_DOT_CONFIG_DIR`` if set (tests), else ``$XDG_CONFIG_HOME/gs-dot``."""
    override = os.environ.get("GS_DOT_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME", "").strip() or str(Path.home() / ".config")
    return Path(base).expanduser() / "gs-dot"


class SettingsStore:
    """Small JSON document with the model choice, interview profile and answer language."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else config_dir() / "settings.json"
        self._data: dict = {MODEL_KEY: None, ASSIST_MODEL_KEY: None, PROFILE_KEY: "", ANSWER_LANG_KEY: "es"}
        self._load()

    # -- reads ------------------------------------------------------------

    @property
    def translator_model(self) -> str | None:
        return self._data.get(MODEL_KEY)

    @property
    def assist_model(self) -> str | None:
        return self._data.get(ASSIST_MODEL_KEY) or None

    @property
    def profile(self) -> str:
        return self._data.get(PROFILE_KEY) or ""

    @property
    def answer_lang(self) -> str:
        return self._data.get(ANSWER_LANG_KEY) or "es"

    def as_dict(self) -> dict:
        return {key: self._data.get(key) for key in sorted(ALLOWED_KEYS)}

    # -- writes -----------------------------------------------------------

    def update(self, changes: dict) -> dict:
        """Validate, persist, then apply in memory (an unknown key writes nothing)."""
        changes = dict(changes)
        if ASSIST_MODEL_KEY in changes and isinstance(changes[ASSIST_MODEL_KEY], str):
            if not changes[ASSIST_MODEL_KEY].strip():
                changes[ASSIST_MODEL_KEY] = None
        validate_changes(changes)
        data = dict(self._data)
        data.update(changes)
        self._write(data)  # a failed write must leave both the file and memory untouched
        self._data = data
        return self.as_dict()

    # -- file -------------------------------------------------------------

    def _load(self) -> None:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        except OSError as exc:
            log.warning("cannot read %s: %s", self.path, exc)
            return
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            parsed = None
        if not isinstance(parsed, dict):
            self._set_aside(raw)
            return
        value = parsed.get(MODEL_KEY)
        if value is None or isinstance(value, str):
            self._data[MODEL_KEY] = value
        elif MODEL_KEY in parsed:
            log.warning("ignoring invalid translatorModel in %s", self.path)
        assist = parsed.get(ASSIST_MODEL_KEY)
        if assist is None or isinstance(assist, str):
            self._data[ASSIST_MODEL_KEY] = assist if (isinstance(assist, str) and assist.strip()) else None
        elif ASSIST_MODEL_KEY in parsed:
            log.warning("ignoring invalid assistModel in %s", self.path)
        profile = parsed.get(PROFILE_KEY)
        if isinstance(profile, str) and len(profile) <= MAX_PROFILE_CHARS:
            self._data[PROFILE_KEY] = profile
        elif PROFILE_KEY in parsed:
            log.warning("ignoring invalid profile in %s", self.path)  # never log its content
        answer_lang = parsed.get(ANSWER_LANG_KEY)
        if isinstance(answer_lang, str) and answer_lang in SUPPORTED_LANGS:
            self._data[ANSWER_LANG_KEY] = answer_lang
        elif ANSWER_LANG_KEY in parsed:
            log.warning("ignoring invalid answerLang in %s", self.path)

    def _set_aside(self, raw: str) -> None:
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        base = self.path.with_name(f"{self.path.name}.corrupt-{stamp}")
        target, counter = base, 1
        while target.exists():
            target = self.path.with_name(f"{self.path.name}.corrupt-{stamp}-{counter}")
            counter += 1
        try:
            self.path.replace(target)
            log.warning("settings file was corrupt; kept it aside at %s", target)
        except OSError as exc:
            log.warning("settings file is corrupt and could not be moved aside: %s", exc)

    def _write(self, data: dict) -> None:
        directory = self.path.parent
        directory.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            os.chmod(directory, 0o700)
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=f".{self.path.name}.", suffix=".tmp")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({key: data.get(key) for key in sorted(ALLOWED_KEYS)}, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
        with contextlib.suppress(OSError):
            os.chmod(self.path, 0o600)
