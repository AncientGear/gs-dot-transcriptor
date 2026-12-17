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
| T1 | S2, S3, S6, S7 | writer: `install.sh` + `gs-dot` CLI skeleton (config file, setup wizard + flags, status/update/uninstall, mode dispatch), shell tests | pending (parent commit) |
| T2 | S4, S6 | writer after T1: daemon mode (venv/CUDA detection, systemd user unit / launchd agent, start/stop/logs/status, UI URL) | — |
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
