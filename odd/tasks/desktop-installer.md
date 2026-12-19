# Installable desktop app: `gs-transcriptor` opens the floating window

The installer also installs the Electron desktop app, and the bare command `gs-transcriptor` becomes the only entry
point: first run asks for the configuration, every run starts the backend and opens the app. Builds on
odd/tasks/installable.md (v0.2.0, main @ cabf92d).

## Specs

- **S1** — User (L1): "si, vamos a hacer el instalador de la app directamente, de igual forma, vamos a quitar lo de
  gs-transcriptor setup y gs-transcriptor start, vamos a hacerlo más dinamico, solo usar gs-transcriptor al momento de
  iniciar y si no se detecta ninguna configuración, pedir los datos de configuración y recién ahí iniciar, si está
  configurado directamente iniciar y abrir la app"
- **S2** — Commands (L2: "Solo `gs-transcriptor` y `--reconfigure`"): `gs-transcriptor` with no saved configuration
  asks for it (same questions and validation as today's setup: mode, GPU, port, languages, engine, Whisper model),
  saves it, then starts; with a saved configuration it starts directly. Starting = bring up the backend for the saved
  mode and open the desktop app. `gs-transcriptor --reconfigure` asks again (flags accepted non-interactively, as
  setup did). Uninstall is `gs-transcriptor --uninstall [--purge]`. `setup`, `start`, `stop`, `status`, `logs`
  subcommands are removed (clean cut). Closing the app stops everything (L2 option text: "Cerrar la app detiene todo").
  Also kept: `--update`, `--help`, `--version` (parent decision L3).
- **S3** — Platforms (L2: "Linux y macOS con audio del sistema en ambos"): the desktop app is installed and works on
  Linux and macOS, including system-audio capture on both (Linux: PipeWire as today; macOS: new).
- **S4** — Electron delivery (L2: "npm al instalar (recomendado)"): the installer runs `npm install` in `desktop/`
  (Node >= 18 required, clear Spanish error otherwise).
- **S5** — Menu entry (L2: "Sí, entrada en el menú (recomendado)"): Linux `~/.local/share/applications/gs-transcriptor.desktop`
  with an icon; macOS a launcher in `~/Applications`; `--uninstall` removes them. Launching from the menu does the
  same as the bare command (first run without a terminal must still be able to ask for the configuration — e.g. a
  terminal window or a graphical prompt; decide and document).
- **S7** — Engine without gentle-shell (L9): "como podemos hacer para instalar gentle-shell dentro de la misma
  instalación? creo que podemos dar la opción de docker como predeterminada si no se detecta gentle-shell en la maquina
  host" → decisions "pi local dentro de la app (recomendado)" and "Docker si está, si no daemon con pi local (recom.)":
  with gentle-shell on the host the engine stays `gentle-shell --` (user's accounts, claude-bridge) and the default mode
  is daemon; without it the installer installs `pi` (npm `@earendil-works/pi-coding-agent`) and the Cuentas helper deps
  inside `~/.local/share/gs-transcriptor`, the engine home lives there, and the wizard's default mode is docker when
  Docker is installed and running, else daemon with the local pi.
- **S6** — Preserve: access-key rules (odd/tasks/docker-portable.md S2), host mode `scripts/gs-dot.sh`, the daemon
  and Docker backends of odd/tasks/installable.md, and all existing tests.

## Tasks

| ID | Specs | Route | Commit |
| :-- | :-- | :-- | :-- |
| T1 | S2, S6 | writer: bare-command flow (config detection, wizard, --reconfigure/--uninstall/--update), backend tied to the app's lifetime (daemon spawned by Electron with the venv; Docker up before / down after), tests | c66a1a4 |
| T2 | S4, S5 | writer after T1: Electron via npm at install, menu entry + icon (Linux .desktop, macOS ~/Applications), uninstall cleanup, tests | 631388b |
| T3 | S3 | writer parallel with T1: macOS system-audio capture in the desktop app (research first) | f8b9e9e, 720cd38, 8c5ca33 |
| T5 | S7, S6 | writer: local pi + Cuentas helper at install, engine/home selection, wizard default mode, tests | 2894c1e |
| T4 | S1–S7 | inline: README, end-to-end on this Linux machine, release | 988e476 |

## Log

- **L1** (user, verbatim): see S1.
- **L2** (user answers): platforms "Linux y macOS con audio del sistema en ambos"; Electron "npm al instalar
  (recomendado)"; commands "Solo `gs-transcriptor` y `--reconfigure`" (option text: "Se quitan también `stop`,
  `status` y `logs`. Cerrar la app detiene todo y para desinstalar se usa `--uninstall`."); menu "Sí, entrada en el menú
  (recomendado)".
- **L3** (parent decisions): keep `--update`, `--help`, `--version` (the install line is otherwise the only way to
  update); daemon mode reuses the desktop app's own spawn mode (desktop/lib/daemon.js already spawns and stops the
  daemon with `GS_DOT_PYTHON`), so the systemd/launchd service is no longer needed for the bare command.
- **L5** (T3, f8b9e9e): Electron 45.6.1 research — macOS 13+ minimum (ScreenCaptureKit; older needs a kext/virtual
  device); 14.2+ uses CoreAudio Tap gated by the TCC «System Audio Recording» permission, and a missing/denied permission
  yields an `ended` audio track with no error; `useSystemPicker` (macOS 15+) bypasses the JS handler; open issue
  electron/electron#52738 reports custom-handler loopback (`useSystemPicker:false`) can stay `ended` without a TCC
  prompt. Implemented desktop/lib/display-media.js policy + darwin loopback in desktop/main.js (same verified origin +
  fresh key, `useSystemPicker:false`), web/app.js display-media path on macOS with a Spanish permission/version message,
  desktop/README.md docs. desktop tests 45/45 (7 new, RED first). NOT verified on a Mac (this machine is Linux); if
  #52738 hits, the fix needs a newer Electron or a decision to use the native picker.
- **L6** (T3 review): native review review-95c79ffe58c8a249 R3-001 — custom-handler loopback can return an `ended` track
  without a TCC prompt (electron#52738). User decision: "Selector nativo en macOS 15+, gate en permisos (recom.)" →
  720cd38: macOS 15+ uses `useSystemPicker: true` (Electron 45.6.1 electron.d.ts:14315-14319 — the JS handler is then
  skipped; 14353-14360 — permission handlers still govern `display-capture`), so on darwin 15+ `media`/`display-capture`
  go through the permission request handler with the daemon origin only and a fresh key proof per grant; macOS 13–14
  keep the custom handler. The correction touched desktop/lib/permissions.js → scope changed; user authorized recover
  → review-1551016557129535 found R3-001 (GS_DOT_LOOPBACK=1 ignored on macOS 15+) → 8c5ca33; validator approved,
  authority burned. desktop tests 49/49. Still not run on a real Mac.
- **L4** (T1, c66a1a4): bare `gs-transcriptor` runs the wizard when install.env is missing (TTY; without a TTY a Spanish
  error naming `--reconfigure`, nothing saved), then launches; configured → launches. `--reconfigure [flags]`,
  `--uninstall [--purge]`, `--update`, `--help`, `--version`; `setup|start|stop|status|logs|config` → exit 2 with the new
  usage. Daemon mode: venv/hash/GPU logic kept, daemon.env 0600, `exec` of desktop Electron with GS_DOT_PYTHON and the
  daemon env, no GS_DOT_URL (spawn mode; desktop/lib/daemon.js spreads process.env and uses GS_DOT_PYTHON/GS_DOT_PORT).
  Docker mode: pull/up/health, Electron attached with GS_DOT_URL + GS_DOT_TOKEN_FILE, `docker compose stop` on exit,
  failure, SIGINT, SIGTERM (volumes kept). systemd/launchd generation removed; --uninstall still cleans a v0.2.0
  unit/plist. Suites 12/17/16/10 ok, RED first. Open: a second CLI launch in Docker mode stops the shared container
  when its Electron exits early (single-instance); desktop settings.json `daemonUrl` overrides spawn mode.

- **L7** (T2, pending parent commit): Electron delivery via npm (S4) — `install.sh` copies the repo (still excluding
  `desktop/node_modules`) and links the CLI first, then checks Node >= 18 and npm with Spanish errors (CLI stays
  installed so the user can retry), runs `npm ci --no-audit --no-fund` in `app/desktop` (or `npm install` without a
  lockfile) with output to `$GS_TRANSCRIPTOR_HOME/logs/npm-install.log` and the log path on failure;
  `GS_TRANSCRIPTOR_SKIP_NPM=1` skips the check/install for tests; `--update` also runs it. Menu entry (S5): Linux
  `${XDG_DATA_HOME:-$HOME/.local/share}/applications/gs-transcriptor.desktop` (`Name=GS Transcriptor`,
  `Exec=env GS_TRANSCRIPTOR_LAUNCHER=menu <bin link>`, `Icon=desktop/assets/gs-transcriptor.png` 256x256 pink dot,
  `Terminal=false`, `Categories=AudioVideo;Utility;`), `update-desktop-database` when present (failure ignored);
  macOS `~/Applications/GS Transcriptor.app` (`Contents/Info.plist` + executable `Contents/MacOS/gs-transcriptor`
  running the bin link with `GS_TRANSCRIPTOR_LAUNCHER=menu`); `--uninstall` removes only files carrying the
  `# gs-transcriptor-managed` marker and warns about foreign ones. First-run-from-menu decision: with the
  `GS_TRANSCRIPTOR_LAUNCHER=menu` marker and no config and no TTY, the CLI opens a terminal running the bare command
  (Linux first available of `x-terminal-emulator -e`, `gnome-terminal --`, `konsole -e`, `xfce4-terminal -x`,
  `xterm -e`; macOS `osascript`/`open -a Terminal`); if none exists it prints the existing Spanish error and also
  shows it via `notify-send`/`zenity` (or `osascript` alert) when present. Scripts without the marker keep the
  non-TTY error. Docker second-launch fix: `docker_start` checks `docker compose ps --status running --services`
  before `up`, and only stops on exit when this invocation actually started the stack, so a second launch while the
  app is open exits via Electron's single-instance lock without stopping the running container. Suites with dash:
  28/17/17/10 ok (run/daemon/docker/installable-regression).
- **L7** (T2, 631388b): install.sh checks Node >= 18 + npm and runs npm ci in desktop/ (CLI stays installed for a
  retry), Linux .desktop + macOS ~/Applications bundle with a `# gs-transcriptor-managed` marker, menu first run without
  configuration opens a terminal running the wizard (`GS_TRANSCRIPTOR_LAUNCHER=menu`; notify-send/zenity fallback),
  Docker mode stops only the stack this launch started. Icon desktop/assets/gs-transcriptor.png (pink dot, placeholder).
- **L8** (T1+T2 review): native review review-66d102f18841ac70 (8c5ca33..7de128b) found 6 blockers — R3-001 menu
  replaced a user's entry; R3-002 uninstall with the app running; R3-003 macOS launcher without the install-time PATH;
  R3-004 npm ci in the live dir broke Electron on failure; R4-001 overlapping Docker launches both stopping the stack;
  R4-002 traps after docker_start — fixed in ab0c883 (191 lines, one test each, RED first). The targeted validator
  accepted all six but rejected a regression (the new mkdir lock had no owner/stale recovery) → lineage ESCALATED
  (terminal). Regression fixed afterwards in da36352 with a test (lock records its pid, taken over when the owner is dead),
  outside the review. Suites 31/18/20/10 ok.
- **L9** (user, verbatim): "como podemos hacer para instalar gentle-shell dentro de la misma instalación? creo que podemos
  dar la opción de docker como predeterminada si no se detecta gentle-shell en la maquina host" — decisions: engine "pi
  local dentro de la app (recomendado)"; default mode "Docker si está, si no daemon con pi local (recom.)". Parent: the
  Cuentas helper needs Node 22+, so the installer requires Node 22.

- **L10** (T5, pending parent commit): built local Pi engine install + defaults (S7, S6). `electron.sh` requires
  Node >= 22 with the exact Spanish errors updated (the Cuentas helper needs it; `desktop_node_major < 22`).
  `lib/gs-transcriptor/engine.sh`: when `gentle-shell` is not on PATH, `install.sh` and `--update` run
  `npm install --prefix <.engine-npm.$$> --no-audit --no-fund @earendil-works/pi-coding-agent@1.8.0` (exact version
  gentle-shell 5.1.0 wraps in the Dockerfile, also pinned by `auth-helper/package.json`/`src/sdk.js`), staged
  `.engine-npm.$$` and swapping `engine/node_modules` only on success (failed npm keeps the previous engine and logs
  to `logs/engine-npm-install.log`, quiet); `GS_TRANSCRIPTOR_SKIP_NPM=1` and a host `gentle-shell` skip it. The
  Cuentas helper reuses that installed SDK via `GS_DOT_PI_SDK` (as in Docker) instead of a second npm install.
  Engine selection: `gentle-shell --` on PATH unchanged; else the local `$GS_TRANSCRIPTOR_HOME/engine/node_modules/.bin/pi`;
  else `none` (still selectable). Local-engine daemon env adds `TRANSLATOR_CMD=<local pi>`,
  `GS_DOT_ENGINE_HOME=$GS_TRANSCRIPTOR_HOME/engine/home` (created 0700) and `GS_DOT_PI_SDK=<engine SDK>`;
  with gentle-shell the daemon env is unchanged and the user's own home is used. Wizard/default mode:
  gentle-shell on PATH → `daemon`; else `docker info` succeeds → `docker`; else `daemon`; `--mode` still overrides,
  and the interactive wizard prints one line explaining the chosen default. `--uninstall` removes the installed
  engine (`node_modules`, etc.) but keeps `engine/home` (accounts) and names `--purge`; `--purge` removes
  `engine/home` too and says accounts lived there. Tests RED first (Node 22 exact error failed, local pi default
  failed), then GREEN with dash: run 42 ok, daemon 20 ok, docker 20 ok, installable-regression 10 ok; `dash -n` and
  `sh -n` clean. No live GUI/daemon/containers and no network npm in tests. Decision: use hardcoded 1.8.0 constant in
  `engine.sh` (matches the helper's pinned SDK; tests can install without `auth-helper/package.json` in staged source).
- **L11** (lock fix + T5 review): native review review-45a788da733d77ae (ab0c883..6180ece) found R3-001 — stale-lock
  takeover not atomic between two waiters → e257316 (Linux: flock(1), released by the kernel; elsewhere a symlink lock
  to the owner pid, reaped only under a second reap link after a re-check). Targeted validator: flock path and simple
  stale recovery fine, but removing a stale reap link left by a crashed reaper was still racy → lineage ESCALATED
  (terminal). Fixed afterwards in 9040b96 with a test, outside the review: a reap link is only removed by its creator; a
  crashed reaper's link stops the launch with the exact paths to delete (macOS/no-flock only). Advisories for later:
  R3-002 orphaned npm staging dirs after a kill; R3-003 npm success without node_modules reported as success; R4-002
  crash window in the engine swap.
- **L12** (icon): design/app-icon/ holds 5 directions (01 punto que escucha, 02 burbuja viva, 03 dos burbujas EN→ES,
  04 subtítulos que laten, 05 monograma GS); user chose "el tercero" → 03 is the chosen artboard, the others are
  alternatives. Exported with Electron offscreen to desktop/assets (gs-transcriptor.svg, -512/-128/.png 256, tray.png
  44 px) and wired in desktop/lib/icon.js (createAppIcon for window/dock, createTrayIcon 22 px), pink dot as fallback.
  Checked: both images load non-empty (256x256, 22x22) under xvfb; desktop tests 49/49.
- **L13** (T4, pending parent commit): README «Instalación» reescrita contra el código (instalador con Node 22+/npm y Pi local si no
  hay `gentle-shell`, entrada de menú e iconos; primer `gs-transcriptor` con asistente y regla daemon→docker→daemon local; menú;
  flags de `--reconfigure`; `--uninstall [--purge]`, `--update`, `--help`, `--version`; archivos, variables, audio del sistema en macOS
  13+/15+ picker/permiso/electron#52738/no probado en Mac real; nota de actualización desde v0.2.0 con subcomandos eliminados);
  `desktop/README.md` menciona `desktop/assets`. E2E aislado en Linux (`HOME`/XDG/`GS_TRANSCRIPTOR_HOME`/`GS_TRANSCRIPTOR_BIN_DIR`
  bajo un `mktemp -d`, sin `gentle-shell` en PATH, puerto 4475, sin Docker ni ventanas en pantalla):
  `GS_TRANSCRIPTOR_SOURCE=<repo> sh install.sh` 19 s (Electron 45.6.1 + pi 1.8.0 local); `--reconfigure --mode daemon --gpu off
  --port 4475 --engine <pi local> --whisper-model tiny` 0 s; `.desktop` con icono 256×256 en XDG_DATA_HOME; `xvfb-run -a env
  GS_DOT_SELFTEST=1 gs-transcriptor` 142 s (venv y Whisper tiny incluidos). Informe: daemon spawned por Electron desde el venv (pid
  1087069), `/health` 200 `{ok:true}`, proof ok (4,7 ms), `trayReady:true`, ventana cargada `http://127.0.0.1:4475/?shell=desktop` con
  captura no vacía; al salir la app el daemon terminó (SIGTERM) y el puerto 4475 quedó libre. El selftest salió 1 y `report.ok:false`
  sólo porque en Xvfb sin window manager `win.minimize()` no hace nada (`hiddenViaIpc:false`, `minimizedToDock:false`).
  `--uninstall --purge` 1 s (rc 0): borró app, enlace, venv, motor local con `engine/home`, `gs-transcriptor`, `gs-dot` y el `.desktop`;
  quedaron en el temp `gs-dot-desktop/` (caché, `settings.json`, `window-state.json`, `logs/daemon.log`) y `applications/mimeinfo.cache`
  (más cachés de npm/pip/HF en el HOME aislado). Sin procesos residuales del temp ni puerto 4475; `rm` bloqueado por el guard
  (el temp queda en `/tmp/gpLoEXst/gaPetM42/gs-transcriptor-e2e.ks8UaX`).
- **L14** (delivery): the range after the escalated review (9040b96 lock fix + d9e03a2 icon) exceeded the native review
  budget because of the design artboards; user decision "Dejarlo sin review automática y subir (recomendado)" — left
  without native review on purpose, backed by its tests. Version 0.3.0. Known leftover: `--uninstall --purge` keeps the
  Electron userData dir `~/.config/gs-dot-desktop` (window state, logs).
