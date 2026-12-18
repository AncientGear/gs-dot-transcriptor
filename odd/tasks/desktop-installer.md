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
- **S6** — Preserve: access-key rules (odd/tasks/docker-portable.md S2), host mode `scripts/gs-dot.sh`, the daemon
  and Docker backends of odd/tasks/installable.md, and all existing tests.

## Tasks

| ID | Specs | Route | Commit |
| :-- | :-- | :-- | :-- |
| T1 | S2, S6 | writer: bare-command flow (config detection, wizard, --reconfigure/--uninstall/--update), backend tied to the app's lifetime (daemon spawned by Electron with the venv; Docker up before / down after), tests | c66a1a4 |
| T2 | S4, S5 | writer after T1: Electron via npm at install, menu entry + icon (Linux .desktop, macOS ~/Applications), uninstall cleanup, tests | — |
| T3 | S3 | writer parallel with T1: macOS system-audio capture in the desktop app (research first) | f8b9e9e, 720cd38, 8c5ca33 |
| T4 | S1–S6 | inline: README, end-to-end on this Linux machine, release | — |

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
