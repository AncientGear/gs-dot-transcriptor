"""Access key (S2): one random key per daemon home, and who may use it.

The daemon is not protected by anything the host can check any more: it may run
in a container published by ``docker-proxy``. So it owns a secret instead.

* The key is 256 random bits (``secrets.token_urlsafe(32)``) written once to
  ``<config dir>/token`` with file mode 0600 in a directory 0700 (an existing
  directory that is ours is re-tightened; one owned by somebody else is
  refused). It is created atomically: the complete key goes to a private temp
  file that is then hard-linked into place, so a second daemon racing for the
  same home either sees no file yet or the winner's whole key.
* A token file that is readable by group/other is tightened to 0600 when it
  belongs to us (a warning is logged); a file owned by somebody else, or an
  empty one, is refused with a clear error instead of guessed at.
* Every ``/api/*`` request needs ``Authorization: Bearer <key>``; every
  WebSocket must send ``{"type":"hello","token":"…"}`` first. Comparisons use
  ``hmac.compare_digest`` so they do not leak the key through timing.
* A shell proves the daemon holds the key before sending it anything:
  ``POST /auth/proof {"nonce": …}`` (unauthenticated, outside ``/api/*``) answers
  HMAC-SHA256(key, ``"gs-dot/server-proof/v1:"`` + nonce). The domain prefix
  means that answer can never be replayed as a client credential.
* Requests that carry an ``Origin`` header must come from the daemon's own
  loopback origin or from ``GS_DOT_ALLOWED_ORIGINS``.

The key is never logged in full: only an interactive terminal gets the URL with
``#token=``, printed to stdout (not through logging); everywhere else the daemon
logs the key file path.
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
import tempfile
from pathlib import Path

from .store import config_dir

log = logging.getLogger("gs-dot")

TOKEN_FILENAME = "token"
TOKEN_BYTES = 32  # 256 bits
TOKEN_CHARS = 43  # len(secrets.token_urlsafe(32))
DIR_MODE = 0o700
FILE_MODE = 0o600
NONCE_MIN_CHARS = 16
NONCE_MAX_CHARS = 512
PROOF_PREFIX = "gs-dot/server-proof/v1:"
PROOF_PATH = "/auth/proof"
CLOSE_UNAUTHORIZED = 4401
CLOSE_FORBIDDEN_ORIGIN = 4403


class AccessKeyError(RuntimeError):
    """The key file exists but must not be used (wrong owner, empty, unreadable)."""


def token_path(directory: Path | str | None = None) -> Path:
    """``<GS_DOT_CONFIG_DIR or $XDG_CONFIG_HOME/gs-dot>/token``."""
    return (Path(directory) if directory is not None else config_dir()) / TOKEN_FILENAME


def _current_uid() -> int | None:
    """The POSIX uid, or None on Windows (no os.getuid): there the user's profile ACLs protect the file."""
    getuid = getattr(os, "getuid", None)
    return getuid() if getuid is not None else None


def _private_dir(directory: Path) -> None:
    """Create the key's directory private from the start, re-tightening one of ours.

    ``mkdir`` gets ``0o700`` up front, so a fresh install never logs the
    "had mode 0775" warning; only a directory that already existed and was
    looser is re-tightened (and worth the warning).
    """
    existed = directory.exists()
    directory.mkdir(parents=True, exist_ok=True, mode=DIR_MODE)
    me = _current_uid()
    if me is None:
        return
    info = directory.stat()
    if info.st_uid != me:
        raise AccessKeyError(
            f"the access key directory {directory} belongs to uid {info.st_uid}, not to you "
            f"(uid {me}); fix its ownership or point GS_DOT_CONFIG_DIR somewhere else"
        )
    mode = stat.S_IMODE(info.st_mode)
    if mode != DIR_MODE:
        try:
            os.chmod(directory, DIR_MODE)
        except OSError as exc:
            raise AccessKeyError(
                f"the access key directory {directory} has mode {mode:04o} and cannot be fixed: {exc}"
            ) from exc
        if existed:
            log.warning("access key directory %s had mode %04o; set it to 0700", directory, mode)


def _read(path: Path) -> str:
    try:
        info = path.stat()
    except OSError as exc:
        raise AccessKeyError(f"cannot read the access key in {path}: {exc}") from exc
    me = _current_uid()
    if me is not None and info.st_uid != me:
        raise AccessKeyError(
            f"the access key file {path} belongs to uid {info.st_uid}, not to you (uid {me}); "
            "fix its ownership or point GS_DOT_CONFIG_DIR somewhere else"
        )
    mode = stat.S_IMODE(info.st_mode)
    if me is not None and mode & 0o077:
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
    _private_dir(target.parent)
    if target.exists():
        return _read(target)
    return _create_key(target)


def _create_key(target: Path) -> str:
    """Write the whole key to a private temp file, then hard-link it into place.

    ``os.link`` fails with ``FileExistsError`` for every loser of a first-start
    race, and by then the winner's file is complete: nobody ever reads a
    half-written key.
    """
    key = secrets.token_urlsafe(TOKEN_BYTES)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{TOKEN_FILENAME}-")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(f"{key}\n")
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(tmp, target)
        except FileExistsError:
            return _read(target)  # another daemon won the race: share its key
        return key
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)  # only the temp name; the linked key stays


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


def proof_response(key: str, nonce: str) -> str:
    """HMAC-SHA256 over the domain prefix and the nonce (server proof, L5).

    Domain separated so the answer is useless as a client credential: it is not
    HMAC(key, nonce) and it is not the key.
    """
    message = f"{PROOF_PREFIX}{nonce}"
    return hmac.new(key.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()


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
    return {f"http://127.0.0.1:{port}", f"http://localhost:{port}", f"http://[::1]:{port}"}


def _normalize(origin: str) -> str:
    return origin.strip().rstrip("/").lower()


def origin_allowed(origin: str | None, allowed: set[str]) -> bool:
    """A missing ``Origin`` (curl, scripts) passes; a present one must be listed."""
    if not origin or not origin.strip():
        return True
    return _normalize(origin) in {_normalize(item) for item in allowed}


def log_startup_hint(key: str, path: Path, *, host: str, port: int) -> None:
    """Print the UI URL with ``#token=`` only to an interactive terminal.

    The URL goes to stdout with ``print`` and never through ``logging``; this is
    the only path that carries the key. Everywhere else (pipes, log files,
    Docker, ``GS_DOT_VPS=1``) only the path is logged, so the key cannot land in
    a log.
    """
    log.info("access key file: %s (open the UI with #token=<key>)", path)
    if not _interactive_terminal():
        return
    ui_host = host if host not in ("0.0.0.0", "::", "") else "127.0.0.1"
    print(f"access key: open http://{ui_host}:{port}/#token={key}", file=sys.stdout, flush=True)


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
