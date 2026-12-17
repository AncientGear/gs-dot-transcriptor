# Installable gs-dot: one-line install + `gs-dot` command (daemon and Docker)

Anyone installs gs-dot with one command and then configures and runs it with a `gs-dot` CLI, either as a background
daemon on the host or in Docker, on Linux and macOS. The desktop app is out of the installer; both modes are used from
the browser. Builds on main @ 89095fd.

## Specs

- **S1** — User (L1): "como podemos hacer que esto sea instalable? es decir, que cualquiera corriendo un comando (no
  scripts/gs-dot.sh) pueda configurar y darle opciones de configuración, si lo quiere daemon, en docker y levantarselo)"
- **S2** — Install (L2: "curl … | sh + comando gs-dot (recomendado)"): one line
  `curl -fsSL https://raw.githubusercontent.com/AncientGear/gs-dot-transcriptor/main/install.sh | sh` installs the app
  under `~/.local/share/gs-dot` and puts a `gs-dot` command in `~/.local/bin` (warns when that dir is not on PATH); it
  never needs root and never touches files outside those dirs and `~/.config/gs-dot`.
- **S3** — Commands (L2 preview, verbatim):
  `gs-dot setup      # asistente: modo, GPU, puerto, idiomas, motor`,
  `gs-dot start      # según el modo elegido`,
  `gs-dot status | logs | stop | update | uninstall`. Every option the wizard asks can also be given as a flag
  (non-interactive), and is saved so `start` needs no arguments.
- **S4** — Modes (L2: "Daemon en segundo plano", "Docker"): **daemon** = a user service (systemd `--user` on Linux,
  launchd agent on macOS) running the daemon from a venv; **docker** = the compose stack with its own home and accounts
  (as today), optional NVIDIA GPU. No desktop app (L3: "Sí: daemon + Docker, se usa desde el navegador"); after `start`
  the command prints how to open the UI (the `#token=` URL only on a terminal, never in logs).
- **S5** — Docker image (L2: "Publicada en GHCR (recomendado)"): a GitHub Actions workflow publishes
  `ghcr.io/ancientgear/gs-dot` (CPU and GPU tags) on release; the docker mode pulls it instead of building.
- **S6** — Platforms (L2: "Linux + macOS"): daemon mode on Linux (CUDA when an NVIDIA GPU works, else CPU) and macOS
  (CPU Whisper); docker mode on both (GPU only on Linux). System audio comes from the browser's tab sharing.
- **S7** — Preserve: `scripts/gs-dot.sh`, the desktop app, the access key rules (odd/tasks/docker-portable.md S2) and
  all existing tests keep working.

## Tasks

| ID | Specs | Route | Commit |
| :-- | :-- | :-- | :-- |
| T1 | S2, S3, S6, S7 | writer: `install.sh` + `gs-dot` CLI skeleton (config file, setup wizard + flags, status/update/uninstall, mode dispatch), shell tests | 1027487 |
| T2 | S4, S6 | writer after T1: daemon mode (venv/CUDA detection, systemd user unit / launchd agent, start/stop/logs/status, UI URL) | pending (parent commit) |
| T3 | S4, S5, S6 | writer after T1, parallel with T2: docker mode on the GHCR image (compose, GPU profile) + GHCR publish workflow | — |
| T4 | S1–S7 | inline: README install section, end-to-end check on this machine | — |

## Log

- **L1** (user, verbatim): "otra cosa, como podemos hacer que esto sea instalable? es decir, que cualquiera corriendo un
  comando (no scripts/gs-dot.sh) pueda configurar y darle opciones de configuración, si lo quiere daemon, en docker y
  levantarselo)"
- **L2** (user answers): distribution "curl … | sh + comando gs-dot (recomendado)"; modes "Daemon en segundo plano,
  Docker"; image "Publicada en GHCR (recomendado)"; platforms "Linux + macOS".
- **L3** (user decision): "Sí: daemon + Docker, se usa desde el navegador" — the installer does not install Electron.
- **L4** (T1): built `install.sh`, `bin/gs-dot`, `lib/gs-dot/{common,daemon,docker}.sh` and `tests/cli/run.sh`.
  Installer copies `GS_DOT_SOURCE` (excluding `.git`, `.venv`, `desktop/node_modules`, `data`, caches) or clones with
  git / downloads the GitHub tarball, swaps `~/.local/share/gs-dot/app` in place, links `~/.local/bin/gs-dot`, warns
  when that dir is not on PATH and ends with `gs-dot setup`. `setup` saves `MODE`, `GPU`, `PORT`, `SOURCE_LANG`,
  `TARGET_LANG`, `ENGINE`, `WHISPER_MODEL` to `${XDG_CONFIG_HOME:-~/.config}/gs-dot/install.env` (dir 0700, file 0600,
  shell-safe quoting, validated before writing; errors exit 2 with Spanish text). Defaults: mode `daemon`, GPU `auto`,
  port `4318`, source `auto`, target `es`, engine `gentle-shell --` when found else `pi` else `none`, Whisper `small`
  on GPU and `base` on CPU/macOS; interactive wizard only when stdin is a TTY and no flags. `start/stop/status/logs`
  dispatch by saved mode to the T2/T3 stubs (`gs-dot: modo <x> todavía no implementado`, exit 2); `status` without
  config asks for `gs-dot setup`. `config` prints only the seven saved keys (never the token). `update` does
  `git pull --ff-only`, re-runs the local source recorded in `.gs-dot-source`, or re-downloads `install.sh`, then asks
  for `gs-dot start`; `uninstall` stops via a subshell (stub exit ignored), removes app/home/bin link and asks before
  `~/.config/gs-dot` (`--purge` removes it non-interactively and mentions the access key). Tests: `dash tests/cli/run.sh`
  and `sh tests/cli/run.sh` both pass (12 checks); `dash -n`/`sh -n` syntax checks pass; `shellcheck` not installed.
  RED observed first (`install.sh` missing). Decisions: install config keys are unprefixed; `ENGINE` is saved in
  both modes (docker ignores it and uses the image engine); local installs record their source inside the app dir
  for `update`; `.gs-dot-source` is removed with the app dir. Open for T2/T3: read these keys via `load_config` in
  `lib/gs-dot/common.sh`; map `GPU`/`WHISPER_MODEL`/`PORT`/`ENGINE` to daemon/docker env, and replace only the
  `*_start/*_stop/*_status/*_logs` stubs. Commit left to the parent (worker does not run git commit).
- **L5** (T2): built daemon mode in `lib/gs-dot/daemon.sh` and `tests/cli/daemon.sh`. `start` checks
  `python3 >= 3.10` (Spanish errors for missing/old), creates/updates `$GS_DOT_HOME/venv` with a requirements hash
  stamp (`venv/.gs-dot-deps`, includes the resolved GPU state and the contents of requirements.txt plus
  requirements-gpu.txt only when GPU resolves on: `GPU=on` on Linux or `auto` with a working `nvidia-smi`; macOS is
  always CPU even with `--gpu on`, with a notice). Generates `$GS_DOT_CONFIG_DIR/daemon.env` (dir 0700, file 0600,
  atomic, shell-quoted via `gs_dot_quote`) with the backend's real variables from `backend/app/config.py`:
  `GS_DOT_HOST=127.0.0.1`, `GS_DOT_PORT=$PORT`, `WHISPER_MODEL`, `WHISPER_DEVICE=cuda|cpu`, `TRANSLATOR_CMD=ENGINE`
  or `TRANSLATOR=none` when `ENGINE=none`, plus `GS_DOT_CONFIG_DIR` so the daemon reads the same config/key dir as
  the CLI even when XDG_CONFIG_HOME is not inherited. `SOURCE_LANG`/`TARGET_LANG` are skipped because config.py has no
  env vars for them (`session.py` defaults target=es/source=auto and the web UI sends the chosen pair). Linux writes
  `~/.config/systemd/user/gs-dot.service` (WorkingDirectory `$GS_DOT_HOME/app/backend`, EnvironmentFile daemon.env,
  ExecStart `$GS_DOT_HOME/venv/bin/python -m app.main`, Restart=on-failure) and runs `systemctl --user daemon-reload`
  plus `enable --now`; when `systemctl --user` is unavailable it falls back to a nohup daemon with pid file
  `$GS_DOT_HOME/run/daemon.pid` and log `$GS_DOT_HOME/logs/daemon.log` (idempotent via live pid check). macOS writes
  `~/Library/LaunchAgents/com.ancientgear.gs-dot.plist` (EnvironmentVariables embedded, log daemon.log, RunAtLoad,
  KeepAlive) and uses `launchctl bootout`/`bootstrap gui/$UID`. `start` waits up to 120 s for `/health` at
  `http://127.0.0.1:$PORT/health`, then prints the `#token=` URL only when stdout is a TTY, else the key file path
  (`$GS_DOT_CONFIG_DIR/token`); the key never lands in daemon.env/unit/plist/pid/log or non-TTY output. `status`
  prints mode/port/GPU/service state/health; `logs` follows `journalctl --user -u gs-dot.service -f` on Linux systemd
  or tails the log file; `stop` only stops (unit/plist/daemon.env/venv/token stay). Added `daemon_remove` to stop,
  disable and remove the unit/plist (plus daemon-reload on Linux) — **bin/gs-dot uninstall currently only calls
  daemon_stop, so it must also call daemon_remove** (bin/gs-dot was outside T2's edit surface and was not touched).
  Tests: RED first (`dash tests/cli/daemon.sh` failed against the old stub: `linux start exited non-zero: gs-dot: modo
  daemon todavía no implementado`), then GREEN — `dash tests/cli/daemon.sh` and `sh tests/cli/daemon.sh` pass (22
  checks, including a preserved `uninstall --purge` daemon-mode case), `dash -n`/`sh -n` pass; `shellcheck` not installed. Covers S4/S6 and the daemon side of S3; preserves S7
  except that T1 `tests/cli/run.sh` now stops at its obsolete daemon-stub assertion (`FAIL: daemon start expected exit
  2, got 1`); `tests/cli/run.sh` is outside T2's edit surface, so the parent must update or authorize that check.
  Live check: isolated `GS_DOT_HOME`/`XDG_CONFIG_HOME`/port 4471 with a fake `systemctl` forcing the nohup fallback:
  installed from `GS_DOT_SOURCE`, created the venv, started pid 612729, `/health` returned `{"ok":true}`, `status`
  showed mode daemon / port 4471 / gpu off / active pid / health ok, token was 0600 and the key never appeared in
  daemon.env or non-TTY output, `stop` killed pid 612729 and left no processes; scratch remains at
  `/tmp/gp2vvAeA/gaXkxpm2/tmp.1TFoPV8vLL` (tool guard blocked rm; parent to remove). Commit left to the parent.
