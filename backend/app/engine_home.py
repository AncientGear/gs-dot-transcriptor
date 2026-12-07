"""Which agent home the translation engine (and its sign-ins) uses (S3).

Two modes:

* **host** (default, today's behaviour): the engine runs exactly as before, with
  the user's own Gentle Shell home, so ``claude-bridge`` keeps working. The
  sign-in view then edits *that* home's ``auth.json`` and says so in the UI.
  The directory is resolved here so the sign-in helper writes where the engine
  reads: ``PI_CODING_AGENT_DIR`` when set, else what ``gentle-shell --version
  --json`` reports as its home, else Pi's own ``~/.pi/agent``.
* **private** (``GS_DOT_ENGINE_HOME=<dir>``, used by Docker): the engine is
  started with that home (``gentle-shell --home <dir>`` / ``pi --agent-dir
  <dir>``) *and* with ``PI_CODING_AGENT_DIR=<dir>`` in its environment, which is
  what reaches an unknown wrapper (``node cli.js``) that spawns Pi itself; the
  sign-in helper writes ``<dir>/auth.json``. Nothing of the user's home is
  touched. A command that pins a different home is refused instead of silently
  ignoring ``GS_DOT_ENGINE_HOME``.

``auth.json`` and ``models.json`` always live at the top of the agent home,
which is why the same resolution serves both the engine and the helper.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Sequence

log = logging.getLogger(__name__)

MODE_HOST = "host"
MODE_PRIVATE = "private"
AUTH_FILE = "auth.json"
MODELS_FILE = "models.json"
AGENT_DIR_ENV = "PI_CODING_AGENT_DIR"
PROBE_TIMEOUT_S = 10.0
# Wrappers that can be pointed at another agent home, and the flag each one takes.
HOME_FLAGS = {"gentle-shell": "--home", "pi": "--agent-dir"}
# Flags that pin an agent home themselves; ``--agent-dir`` also arrives as ``--agent-dir=<dir>``.
HOME_ARG_NAMES = frozenset(HOME_FLAGS.values())


@dataclass(frozen=True)
class EngineHome:
    """The agent home the engine uses, and where its credentials live."""

    mode: str = MODE_HOST
    dir: Path | None = None

    @property
    def auth_path(self) -> Path | None:
        return None if self.dir is None else self.dir / AUTH_FILE

    @property
    def models_path(self) -> Path | None:
        return None if self.dir is None else self.dir / MODELS_FILE

    @property
    def is_private(self) -> bool:
        return self.mode == MODE_PRIVATE


def engine_home(settings) -> EngineHome:
    """The configured home: private when ``GS_DOT_ENGINE_HOME`` is set, else the host's."""
    configured = (getattr(settings, "engine_home", "") or "").strip()
    if configured:
        return EngineHome(mode=MODE_PRIVATE, dir=Path(configured).expanduser())
    return EngineHome(mode=MODE_HOST, dir=host_agent_dir(settings))


def host_agent_dir(settings, *, probe: bool = True) -> Path | None:
    """Where the user's own engine keeps ``auth.json``.

    ``PI_CODING_AGENT_DIR`` wins (Pi honours it), then whatever the installed
    Gentle Shell reports as its home, then Pi's default. The probe is best
    effort: a missing or unhelpful ``gentle-shell`` is not an error.
    """
    override = os.environ.get(AGENT_DIR_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    command = _command(settings)
    if probe and command and Path(command[0]).name == "gentle-shell":
        probed = _gentle_shell_home(command[0])
        if probed is not None:
            return probed
    return Path.home() / ".pi" / "agent"


def _command(settings) -> list[str]:
    return list(getattr(settings, "translator_cmd", ()) or ())


def _gentle_shell_home(binary: str) -> Path | None:
    """``gentle-shell --version --json`` -> ``home.dir`` (never raises)."""
    try:
        result = subprocess.run(
            [binary, "--version", "--json"],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("no pude preguntarle a %s por su home: %s", binary, exc)
        return None
    for line in reversed(result.stdout.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        home = payload.get("home") if isinstance(payload, dict) else None
        directory = home.get("dir") if isinstance(home, dict) else None
        if isinstance(directory, str) and directory.strip():
            return Path(directory).expanduser()
    return None


def with_home_flag(command: Sequence[str], home: str | None) -> list[str]:
    """Point the engine command at ``home`` (before the wrapper's ``--``)."""
    argv = list(command)
    if not home or not argv:
        return argv
    flag = HOME_FLAGS.get(Path(argv[0]).name)
    if flag is None:
        return argv  # an unknown wrapper keeps its own argv; ``home_env`` still reaches it
    index = argv.index("--") if "--" in argv else len(argv)
    return [*argv[:index], flag, home, *argv[index:]]


def home_env(home: str | None) -> dict[str, str]:
    """Environment that points *any* engine -- and whatever it spawns -- at ``home`` (F1).

    ``PI_CODING_AGENT_DIR`` is how Pi applies its own ``--agent-dir``
    (docs/environment-variables.md, ``dist/cli/agent-dir-arg.js``), and a child
    process inherits it, so a wrapper we have no flag for (``node cli.js``) still
    gets the right home instead of silently using the user's ``~/.pi/agent``.
    """
    if not home:
        return {}
    return {AGENT_DIR_ENV: str(Path(home).expanduser())}


def home_conflict(command: Sequence[str], home: str | None) -> str | None:
    """A clear refusal when the engine command pins a *different* agent home.

    The environment cannot win against an explicit ``--agent-dir``/``--home``, so
    pretending the private home is in use would send sign-ins to credentials the
    engine never reads. Every argument counts, including those after the
    wrapper's ``--``: there the flag is meant for the engine itself, and
    ``gentle-shell -- --agent-dir /other`` does run Pi with that other home.
    Paths are compared as the OS resolves them, so a relative or symlinked
    spelling of the private home is the same home, not a conflict.
    """
    if not home:
        return None
    wanted = _resolved(home)
    argv = list(command)
    for index, arg in enumerate(argv):
        name, equals, inline = arg.partition("=")
        if name not in HOME_ARG_NAMES:
            continue
        value = inline if equals else (argv[index + 1] if index + 1 < len(argv) else "")
        if not value:
            continue
        if _resolved(value) != wanted:
            return (
                f"el comando del motor fija su propio home ({name} {value}) y no puedo garantizar "
                f"que use GS_DOT_ENGINE_HOME ({wanted}). Quitá ese flag: el daemon le pasa el home privado."
            )
    return None


def _resolved(path: str) -> Path:
    """The path as the OS resolves it (``.``/``..``, relative segments and symlinks included)."""
    try:
        return Path(path).expanduser().resolve()
    except OSError:  # a symlink loop or an unreadable parent: compare it as written
        return Path(path).expanduser()


__all__ = [
    "AGENT_DIR_ENV",
    "AUTH_FILE",
    "MODE_HOST",
    "MODE_PRIVATE",
    "MODELS_FILE",
    "EngineHome",
    "engine_home",
    "home_conflict",
    "home_env",
    "host_agent_dir",
    "with_home_flag",
]
