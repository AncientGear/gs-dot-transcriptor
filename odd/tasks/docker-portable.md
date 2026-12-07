# Portable Docker mode, Gentle Dot style (gs-dot)

Make the daemon portable in Docker the way Gentle Dot does: the container owns its own engine home and sign-ins
(created and refreshed inside it), clients authenticate with an access key instead of the host-only /proc check,
and the Electron overlay can attach to a daemon running in Docker. Builds on odd/tasks/desktop-realtime.md (HEAD d24dd25).

## Specs

- **S1** — User: "y esto, como lo resolvió gentle-dot? puedes revisar? para ver si existe otra alternativa para poder usar docker, la idea de esto es que sea portable"
  Decision (L2): "Estilo gentle-dot completo (recomendado)" — login inside the container from an «Cuentas» screen in the dot,
  access key instead of /proc, own volume; Claude in Docker only with an Anthropic API key; claude-bridge only in host mode.
- **S2** — Access key (from Gentle Dot, L3): the daemon creates a random 256-bit key in its data dir (file 0600, dir 0700)
  once and keeps it; every WebSocket must send `{"type":"hello","token":…}` first (constant-time compare) or is closed
  with 4401; every `/api/*` except `/health` requires `Authorization: Bearer <key>`; requests with an `Origin` outside
  the allowlist (127.0.0.1:<port>, localhost:<port>, plus `GS_DOT_ALLOWED_ORIGINS`) get 403. The browser receives the key
  via `#token=…` in the URL, stores it in sessionStorage and removes it from the address bar. The key is never logged
  in full. The Electron shell grants media/display-capture only to the configured daemon origin and only after the
  daemon proved it holds the key (it reads the key file; for Docker, from a path the user configures).
- **S3** — Sign-in inside the daemon's own engine home (from Gentle Dot, L3): an «Cuentas» view in the dot lists the
  engine's providers and their sign-in state, and starts OAuth or API-key sign-in through Pi's `ModelRuntime.login()`
  (Node SDK helper) on the same `auth.json` the RPC engine uses; prompts, auth URLs and device codes are shown in the
  dot; the RPC engine restarts when idle after new credentials. Anthropic subscription OAuth is not offered in this
  flow (API key only), mirroring Gentle Dot. Host mode keeps using the user's own Gentle Shell home (claude-bridge works).
- **S4** — Docker image: no host auth.json mount; engine home, settings, access key and Whisper models persist in a
  named volume; works on CPU by default and on NVIDIA GPU with an opt-in compose profile; the Electron app can attach
  to it (configured daemon URL + key file) and the browser can use it via `#token=`.
- **S5** — Preserve: host mode (`scripts/gs-dot.sh`) and everything in odd/tasks/desktop-realtime.md S1–S6 keep working.

## Tasks

| ID | Specs | Route | Commit |
| :-- | :-- | :-- | :-- |
| T1 | S2, S5 | writer: access key in daemon + web + Electron (replace /proc trust with key proof), tests | — |
| T2 | S3, S5 | writer after T1: Node sign-in helper over ModelRuntime, auth protocol, «Cuentas» view, engine restart | — |
| T3 | S4, S1 | writer after T2: Dockerfile/compose (volume, CPU + GPU profile), Electron attach-to-Docker config, docs | — |

## Log

- **L1** (user, verbatim): "y esto, como lo resolvió gentle-dot? puedes revisar? para ver si existe otra alternativa para poder usar docker, la idea de esto es que sea portable"
- **L2** (user decision): "Estilo gentle-dot completo (recomendado)".
- **L3** (research, gentle-dot@main): credentials never copied from host; API keys via .env or sign-in from the web UI
  inside the container via `ModelRuntime.create({authPath, modelsPath}).login(providerId, type, interaction)`
  (packages/daemon/src/auth.ts:79-104), interaction relayed as `auth_prompt`/`auth_event`/`auth_done` over WS;
  `UNSUPPORTED_METHODS = { anthropic: "oauth" }` (auth.ts:108-122, "cannot be used legally from here"); access key
  `<dataDir>/token` 0600, WS hello token with constant-time compare, close 4401, Origin allowlist, `#token=` in URL
  stored in sessionStorage (daemon.ts:140-157, 444-451, 580-607; design.md:78, 279, 310); no GPU in its Docker image.
  Pi RPC has no login command; `/login` is terminal-only (design.md:131).
