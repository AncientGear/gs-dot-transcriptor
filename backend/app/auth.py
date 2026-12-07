"""Access key (S2): one random key per daemon home, and who may use it.

The daemon is not protected by anything the host can check any more: it may run
in a container published by ``docker-proxy``. So it owns a secret instead.

* The key is 256 random bits (``secrets.token_urlsafe(32)``) written once to
  ``<config dir>/token`` with file mode 0600 in a directory 0700. It is created
  atomically (``O_CREAT | O_EXCL``) and reused forever after; a second daemon
  racing for the same home reads the key the winner wrote.
* A token file that is readable by group/other is tightened to 0600 when it
  belongs to us (a warning is logged); a file owned by somebody else, or an
  empty one, is refused with a clear error instead of guessed at.
* Every ``/api/*`` request needs ``Authorization: Bearer <key>``; every
  WebSocket must send ``{"type":"hello","token":"…"}`` first. Comparisons use
  ``hmac.compare_digest`` so they do not leak the key through timing.
* Requests that carry an ``Origin`` header must come from the daemon's own
  loopback origin or from ``GS_DOT_ALLOWED_ORIGINS``.

The key is never logged in full: only a terminal gets the URL with ``#token=``
(so the browser can pick it up once); everywhere else the daemon logs the path.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import logging
import os
import secrets
import stat
import sys
from pathlib import Path

from .store import config_dir

log = logging.getLogger("gs-dot")

TOKEN_FILENAME = "token"
TOKEN_BYTES = 32  # 256 bits
TOKEN_CHARS = 43  # len(secrets.token_urlsafe(32))
DIR_MODE = 0o700
FILE_MODE = 0o600
NONCE_MAX_CHARS = 512
CLOSE_UNAUTHORIZED = 4401
CLOSE_FORBIDDEN_ORIGIN = 4403


class AccessKeyError(RuntimeError):
    """The key file exists but must not be used (wrong owner, empty, unreadable)."""


def token_path(directory: Path | str | None = None) -> Path:
    """``<GS_DOT_CONFIG_DIR or $XDG_CONFIG_HOME/gs-dot>/token``."""
    return (Path(directory) if directory is not None else config_dir()) / TOKEN_FILENAME


def _private_dir(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IMODE(directory.stat().st_mode)
    if mode != DIR_MODE:
        with contextlib.suppress(OSError):
            os.chmod(directory, DIR_MODE)
            log.warning("access key directory %s had mode %04o; set it to 0700", directory, mode)


def _read(path: Path) -> str:
    try:
        info = path.stat()
    except OSError as exc:
        raise AccessKeyError(f"cannot read the access key in {path}: {exc}") from exc
    if info.st_uid != os.getuid():
        raise AccessKeyError(
            f"the access key file {path} belongs to uid {info.st_uid}, not to you (uid {os.getuid()}); "
            "fix its ownership or point GS_DOT_CONFIG_DIR somewhere else"
        )
    mode = stat.S_IMODE(info.st_mode)
    if mode & 0o077:
        try:
            os.chmod(path, FILE_MODE)
            log.warning("the access key file %s had mode %04o; tightened it to 0600", path, mode)
        except OSError as exc:
            raise AccessKeyError(f"the access key file {path} has mode {mode:04o} and cannot be fixed: {exc}") from exc
    try:
        key = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise AccessKeyError(f"cannot read the access key in {path}: {exc}") from exc
    if not key:
        raise AccessKeyError(
            f"the access key file {path} is empty; delete it and start the daemon again to create a new key"
        )
    return key


def load_or_create_key(path: Path | str | None = None) -> str:
    """Read the key, creating it once with 0600 in a 0700 directory."""
    target = Path(path) if path is not None else token_path()
    if target.exists():
        return _read(target)

    _private_dir(target.parent)
    key = secrets.token_urlsafe(TOKEN_BYTES)
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, FILE_MODE)
    except FileExistsError:
        return _read(target)  # another daemon wrote it first: share its key
    try:
        os.fchmod(fd, FILE_MODE)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(f"{key}\n")
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(target)  # never leave a half-written key behind
        raise
    with contextlib.suppress(OSError):
        os.chmod(target, FILE_MODE)
    return key


def matches(key: str, candidate: object) -> bool:
    """Constant-time comparison of a presented key with the daemon's key."""
    if not isinstance(candidate, str) or not candidate:
        return False
    return hmac.compare_digest(key.encode("utf-8"), candidate.encode("utf-8"))


def bearer_key(header: str | None) -> str | None:
    """``Authorization: Bearer <key>`` -> ``<key>`` (``None`` for anything else)."""
    if not header:
        return None
    scheme, _, value = header.partition(" ")
    if scheme.strip().lower() != "bearer":
        return None
    return value.strip() or None


def challenge_response(key: str, nonce: str) -> str:
    """HMAC-SHA256 over the nonce, keyed with the access key (shell proof, S2)."""
    return hmac.new(key.encode("utf-8"), nonce.encode("utf-8"), hashlib.sha256).hexdigest()


def parse_allowed_origins(raw: str | None) -> set[str]:
    """Extra origins from ``GS_DOT_ALLOWED_ORIGINS``: a JSON list or comma-separated."""
    text = (raw or "").strip()
    if not text:
        return set()
    values: object = None
    if text.startswith("["):
        try:
            values = json.loads(text)
        except json.JSONDecodeError:
            values = None
    if not isinstance(values, list):
        values = text.split(",")
    return {_normalize(value) for value in values if isinstance(value, str) and value.strip()}


def default_origins(port: int) -> set[str]:
    """The daemon's own origins: the browser UI is served from loopback."""
    return {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}


def _normalize(origin: str) -> str:
    return origin.strip().rstrip("/").lower()


def origin_allowed(origin: str | None, allowed: set[str]) -> bool:
    """A missing ``Origin`` (curl, scripts) passes; a present one must be listed."""
    if not origin or not origin.strip():
        return True
    return _normalize(origin) in {_normalize(item) for item in allowed}


def log_startup_hint(key: str, path: Path, *, host: str, port: int) -> None:
    """Print the UI URL with ``#token=`` only to an interactive terminal.

    Everywhere else (pipes, log files, Docker, ``GS_DOT_VPS=1``) only the path is
    logged, so the key never lands in a log.
    """
    if _interactive_terminal():
        ui_host = host if host not in ("0.0.0.0", "::", "") else "127.0.0.1"
        log.info("access key: open http://%s:%d/#token=%s", ui_host, port, key)
    else:
        log.info("access key file: %s (open the UI with #token=<key>)", path)


def _interactive_terminal() -> bool:
    if os.environ.get("GS_DOT_VPS", "").strip().lower() in ("1", "true", "yes"):
        return False
    if _in_container():
        return False
    try:
        return bool(sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


def _in_container() -> bool:
    if os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv"):
        return True
    return bool(os.environ.get("container", "").strip())
