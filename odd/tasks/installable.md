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
- **S8** — Rename (L9): the command is `gs-transcriptor` (user: "vamos a cambiar el comando de gs-dot a gs-transcriptor
  o algun comando que haga relacionado a transcriptor"; decisions "gs-transcriptor (recomendado)", "Solo el comando y lo
  que se instala (recomendado)", "Corte limpio"). Renamed: the command and its symlink, `~/.local/share/gs-transcriptor`,
  `~/.config/gs-transcriptor` (install.env, daemon.env, docker bind dir), `gs-transcriptor.service`, the launchd label,
  the compose project/volume, the installer env vars (`GS_TRANSCRIPTOR_*`), `lib/gs-transcriptor/`. Unchanged: the
  daemon and its data dir `~/.config/gs-dot` (access key, settings), the desktop app, the image `ghcr.io/ancientgear/gs-dot`,
  `scripts/gs-dot.sh`. No migration: a v0.1.0 install is removed with `gs-dot uninstall` and reinstalled.
- **S7** — Preserve: `scripts/gs-dot.sh`, the desktop app, the access key rules (odd/tasks/docker-portable.md S2) and
  all existing tests keep working.

## Tasks

| ID | Specs | Route | Commit |
| :-- | :-- | :-- | :-- |
| T1 | S2, S3, S6, S7 | writer: `install.sh` + `gs-dot` CLI skeleton (config file, setup wizard + flags, status/update/uninstall, mode dispatch), shell tests | 1027487, 0cdfea0 |
| T2 | S4, S6 | writer after T1: daemon mode (venv/CUDA detection, systemd user unit / launchd agent, start/stop/logs/status, UI URL) | 458233f |
| T3 | S4, S5, S6 | writer after T1, parallel with T2: docker mode on the GHCR image (compose, GPU profile) + GHCR publish workflow | b360c4b |
| T5 | S8, S7 | writer: rename the command and everything the installer owns to `gs-transcriptor` (clean cut), tests, README | 8dcbe7c |
| T4 | S1–S7 | inline: README install section, end-to-end check on this machine | ff1b5e6 |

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
- **L6** (T3): completed docker mode in `lib/gs-dot/docker.sh`, `tests/cli/docker.sh`, `.github/workflows/docker-publish.yml` and the mode-dispatch check in `tests/cli/run.sh` (kept the interrupted writer's work; audited and fixed the macOS uid gap). `docker_start` checks `docker`/`docker compose`/`docker info` with exact Spanish errors, resolves GPU only on Linux (`GPU=on` on macOS warns and uses CPU), creates `$GS_DOT_CONFIG_DIR/docker` (0700, owner checked, separate from daemon files), writes `$GS_DOT_HOME/docker/compose.yaml` (project `gs-dot`, named volume `gs-dot-home` → `/home/app`, bind `$GS_DOT_CONFIG_DIR/docker` → `/home/app/.config/gs-dot`, `127.0.0.1:$PORT:4318`, `GS_DOT_ALLOWED_ORIGINS` with both loopback origins, `WHISPER_MODEL`/`WHISPER_DEVICE`/`WHISPER_COMPUTE_TYPE` from install.env, image `ghcr.io/ancientgear/gs-dot:${GS_DOT_IMAGE:-latest}` with `-gpu` tag and `gpus: all` only on Linux GPU), runs `docker compose pull` before `up -d` (never builds), waits up to 180 s for `/health`, prints the `#token=` URL only on a TTY and otherwise the token file path, and never writes the key into generated files/logs. `docker_stop` runs `down` keeping volumes; `docker_status` shows mode/port/GPU/container state/health; `docker_logs` follows logs; `docker_remove` runs `down --volumes` when Docker is available and removes the generated compose dir. **uid decision:** the published image runs as uid 1000; whenever the host uid is not 1000 (native Linux or macOS Docker Desktop, where the bind mount keeps the host uid), compose maps `user: <host_uid>:<host_gid>` on the main service and adds a one-shot root `gs-dot-init` service that chowns `/home/app` to the host uid/gid, so the user-owned 0700 bind dir and the named volume are both writable; uid 1000 uses the image default with no init service. **Purge behaviour:** `bin/gs-dot uninstall` calls `( docker_stop; docker_remove )` without purge information, so `docker_remove` always keeps the `$GS_DOT_CONFIG_DIR/docker` bind dir (it holds the key/settings); non-purge uninstall keeps it, while `uninstall --purge` removes the whole `$GS_DOT_CONFIG_DIR` including the docker bind dir. Workflow publishes on `release: published` and `workflow_dispatch` with `contents: read`/`packages: write`, `docker/login-action` + `GITHUB_TOKEN`, `docker/metadata-action` tags `<version>`, `latest`, `<version>-gpu`, `latest-gpu`, and `docker/build-push-action` targets `runtime` (CPU) and `gpu` (GPU); not triggered or pushed here. Tests: RED first for the macOS foreign-uid case (`FAIL: macOS maps the host uid for the bind dir`), then GREEN; `dash tests/cli/docker.sh` (11 checks), `dash tests/cli/run.sh` (11), `dash tests/cli/daemon.sh` (24), `dash tests/cli/installable-regression.sh` (10) all pass; `dash -n`/`sh -n` pass; workflow YAML parses; safe live check `docker compose -f <generated> config` passed for CPU, GPU, Linux uid 1234 and macOS uid 501, with scratch cleaned. Covers S4/S5/S6 and the docker side of S3, preserving S7. Commit left to the parent.
- **L7** (installer review): native review review-d3101ce9200fa6f5 over d9e35ae..ae947c0 (whole installer) found 8
  blockers — R3-001/R4-001 nohup stop signalled any live pid from a stale pid file; R3-002 start did not restart a
  running daemon; R3-003 EnvironmentFile/WorkingDirectory split paths with spaces; R3-005 uninstall skipped
  daemon_remove when stop failed; R3-006 commands ignored trailing arguments; R4-002 docker_remove reported success
  with Docker down; R4-003 daemon_remove deleted runtime files of a service it could not stop — fixed in a0099d5
  (185 diff lines, one test per finding, RED on the base); targeted validator approved, authority burned. Also
  incident: 7 empty object files in .git/objects (interrupted writes at 18:59/19:04); the only reachable one
  (tests/cli/run.sh blob 4fda984) was rewritten from the identical worktree file; fsck clean. Advisories for later:
  R1-001 install over a symlink to a directory; R1-002 macOS plist with TRANSLATOR_CMD is 0644; R1-004 fixed compose
  project/volume names collide across accounts on one Docker daemon; R3-004 systemd unit dir ignores
  XDG_CONFIG_HOME; R4-004 failed pull blocks starting a cached image; R4-005 signal during the install swap can
  strand the old app.
- **L8** (T4): added the Spanish «Instalación» section to `README.md` before «Uso rápido» (one-line curl; per-mode
  requirements; `gs-dot setup` wizard and all seven flags with values/defaults; start/stop/status/logs/update/uninstall
  `--purge`; UI URL/#token only on a TTY vs key file path; file locations; the six env overrides actually read —
  `GS_DOT_HOME`, `GS_DOT_BIN_DIR`, `GS_DOT_REPO`, `GS_DOT_REF`, `GS_DOT_SOURCE`, `GS_DOT_IMAGE` — plus the existing
  `GS_DOT_HEALTH_TIMEOUT`/`GS_DOT_ALLOWED_ORIGINS`; known limits: no desktop app, `--source-lang`/`--target-lang` saved
  but not read by daemon/Docker yet, GHCR image pending publication via `.github/workflows/docker-publish.yml` and
  package must be public, Docker has its own engine/accounts and Linux-only GPU). Live e2e on this Linux machine, fully
  isolated under `/tmp/gpm6ap63/gaxIwmzJ/gs-dot-e2e.xcd8fX` (`HOME`, `XDG_CONFIG_HOME`, `GS_DOT_HOME`, `GS_DOT_BIN_DIR`
  all inside; fake `systemctl` first on PATH always exits 1): `GS_DOT_SOURCE=<repo> sh install.sh` exit 0; `gs-dot setup
  --mode daemon --gpu off --port 4473 --engine none --whisper-model tiny` exit 0 (`config` showed MODE=daemon, GPU=off,
  PORT=4473, SOURCE_LANG=auto, TARGET_LANG=es, ENGINE=none, WHISPER_MODEL=tiny); `gs-dot start` exit 0 in 224 s (venv
  creation + `requirements.txt` + Whisper tiny first load), forced nohup fallback (fake systemctl log shows only
  `--user show-environment`, exit 1; no unit written in the isolated HOME; real user systemd untouched), pid 95989;
  `gs-dot status` exit 0 (modo daemon, puerto 4473, gpu off, servicio activo pid 95989, health ok); `curl
  http://127.0.0.1:4473/health` -> `{"ok":true}`; `curl -s -o /dev/null -w '%{http_code}' .../api/status` -> `401`;
  token file `0600`, never printed; `gs-dot stop` exit 0, pid 95989 gone, no processes matching the scratch root, port
  4473 free, health curl fails to connect; `gs-dot uninstall --purge` exit 0 and removed the config dir including key;
  after uninstall no gs-dot files remain under the scratch root (`share/` and `xdg/` empty; only our `fake-bin`, its log,
  `home/.cache/pip` and `home/.rustup` stay — scratch left on disk because rm is prohibited, parent to remove). Docker
  mode not run live (image not published yet). Commit left to the parent.
- **L9** (user, verbatim): "vamos a cambiar el comando de gs-dot a gs-transcriptor o algun comando que haga relacionado a
  transcriptor" — decisions: name "gs-transcriptor (recomendado)"; scope "Solo el comando y lo que se instala
  (recomendado)"; compatibility "Corte limpio". Context: v0.1.0 (commit 66bd625) was released with `gs-dot`.
- **L10** (T5): clean-cut rename to `gs-transcriptor` (S8) preserving S7. `git mv bin/gs-dot bin/gs-transcriptor` and
  `git mv lib/gs-dot lib/gs-transcriptor`; every user-facing message, help, usage, error prefix and `--version` now says
  `gs-transcriptor`; installer-owned names are `~/.local/share/gs-transcriptor` (app/venv/logs/run/compose,
  `.gs-transcriptor-source`, `.gs-transcriptor-deps`), `~/.local/bin/gs-transcriptor`, `~/.config/gs-transcriptor`
  (`install.env`, `daemon.env`, docker bind `.../docker`), `gs-transcriptor.service`,
  `~/Library/LaunchAgents/com.ancientgear.gs-transcriptor.plist` / label `com.ancientgear.gs-transcriptor`, compose
  project/service `gs-transcriptor`, init service `gs-transcriptor-init`, named volume `gs-transcriptor-home`, and
  installer env vars `GS_TRANSCRIPTOR_{HOME,BIN_DIR,REPO,REF,SOURCE,IMAGE,HEALTH_TIMEOUT}` (internal
  `GS_TRANSCRIPTOR_*`/`gs_transcriptor_*` names updated too). Unchanged: daemon data dir `~/.config/gs-dot` (token,
  `settings.json`) — `daemon.env` writes `GS_DOT_CONFIG_DIR=$XDG_CONFIG_HOME/gs-dot` while living in
  `$XDG_CONFIG_HOME/gs-transcriptor/daemon.env`, and daemon-mode UI output prints/reads `.../gs-dot/token`; docker bind
  dir is `.../gs-transcriptor/docker` with target `/home/app/.config/gs-dot` and UI output prints
  `.../gs-transcriptor/docker/token`; image `ghcr.io/ancientgear/gs-dot`; `GS_DOT_HOST/PORT/CONFIG_DIR/ALLOWED_ORIGINS`
  and other backend env vars; `scripts/gs-dot.sh`, backend, desktop, web. `uninstall --purge` removes the installer dir
  `~/.config/gs-transcriptor` (including the docker bind/key dir in docker mode) and, in daemon mode, the daemon data
  dir `~/.config/gs-dot` with a message saying the access key lived there; docker mode leaves the unrelated host
  `~/.config/gs-dot` alone; non-purge keeps both and names the actual key dir; a failed mode removal keeps both and the
  app. README «Instalación» updated to the new command, paths, services, variables and split config/daemon data dirs
  (other sections untouched). Tests updated in all four suites (temp dirs `mktemp -d -t` only) plus one test that
  `gs-transcriptor` is installed and no `gs-dot` bin link/dir is created (`tests/cli/run.sh`) and one that daemon.env's
  `GS_DOT_CONFIG_DIR` is `$H/.config/gs-dot` (`tests/cli/daemon.sh`). Verification: `dash tests/cli/run.sh` 13 checks /
  exit 0; `dash tests/cli/daemon.sh` 27 / exit 0; `dash tests/cli/docker.sh` 12 / exit 0; `dash
  tests/cli/installable-regression.sh` 10 / exit 0; `dash -n`/`sh -n` syntax checks pass; `git diff --check` exit 0. `grep
  -rn "gs-dot" install.sh bin lib tests/cli` survivors: repo URL in install.sh:4/18 and bin/gs-transcriptor:372;
  daemon data dir in lib/gs-transcriptor/common.sh:11-12 and docker bind target lib/gs-transcriptor/docker.sh:201; image
  `ghcr.io/ancientgear/gs-dot` in docker.sh:13 and docker tests:200-201,299,314-315,331-332; `GS_DOT_HOST/PORT` and
  `GS_DOT_CONFIG_DIR` daemon env literals in daemon.sh:130-131,143; `GS_DOT_ALLOWED_ORIGINS` in docker.sh:134,184;
  daemon-dir token/env assertions in tests (run.sh negative no-link checks 64-66, daemon token/GS_DOT_CONFIG_DIR tests,
  docker bind-target test, installable-regression daemon token). No live daemon, containers, user `~/.config/gs-dot` or
  units touched; no commit made (T5 pending parent commit).
- **L11** (T5 review): native review of 09a04a7..f10c844 refused twice with lens_context_budget_exceeded (the git mv
  of bin/ and lib/ counts as whole-file delete + add); no authority created. User decision: "Verificador
  independiente y publicar (recomendado)" — this candidate is left without native review on purpose; an independent
  verifier checks the rename before push + v0.2.0.
- **L12** (T5 verified): independent verification of 8dcbe7c — S8, S7 and the rename-affected S2–S6 met; suites
  13/27/12/10 ok; grep survivors only the intended ones; purge semantics per mode confirmed; live nohup e2e on port
  4474 (token in ~/.config/gs-dot, /health ok, /api/status 401, clean uninstall). No findings.
