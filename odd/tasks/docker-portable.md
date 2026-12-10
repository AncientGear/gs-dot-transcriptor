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
| T1 | S2, S5 | writer: access key in daemon + web + Electron (replace /proc trust with key proof), tests | 350e49e, 954fc83, 3e5fea8 (L4–L6) |
| T2 | S3, S5 | writer after T1: Node sign-in helper over ModelRuntime, auth protocol, «Cuentas» view, engine restart | 4fc94b0, correction, 992be67 (L7, L8) |
| T3 | S4, S1 | writer after T2: Dockerfile/compose (volume, CPU + GPU profile), Electron attach-to-Docker config, docs | 082a163, b88092e (L9) |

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
- **L4** (T1 verification, 350e49e): S5 met; S2 unmet — F1 blocker: desktop/lib/auth.js:87 sent `Bearer <key>` to the
  unverified server on /api/auth/challenge, so a key-harvesting impostor passed (reproduced, stolenEqualsKey=true).
  F2: full `#token=` URL went through logging (stderr), landed in a redirected log file. F3: permission check handler
  reads `details.mediaTypes` but Electron passes `mediaType`. F4: existing config dir not re-tightened; `[::1]` origin.
  Native review lineage review-dacbd9a36634b632 ESCALATED (unknown_causality R1-001; refuters corroborated findings on
  verifyDaemon/verifyKey, log_startup_hint, setDisplayMediaRequestHandler); non-blocking: R3-002/R4-002 concurrent
  first start reads an empty key file, R3-003 trailing slash in daemonUrl.
- **L5** (parent design decision for the fix): the shell must never send the key to a server before that server proves
  possession. Server proof moves to an unauthenticated endpoint `POST /auth/proof {nonce}` (outside /api/*, so S2's
  "every /api/* needs the key" stays true) answering HMAC-SHA256(key, "gs-dot/server-proof/v1:" + nonce) — domain
  separated so it can never be used as a client credential. A relay through the configured URL to a real daemon
  reachable elsewhere remains a documented residual risk. The startup URL with the key is printed with print() to
  stdout only when stdout is a TTY and not in a container; logging only ever carries the key file path ("never
  logged in full" = never through logging).
- **L6** (T1 closed): independent re-verification at 954fc83 → S2 met, S5 met, F1–F4/R3-002/R3-003 fixed; advisory N1
  (panel loaded on proof.ok while local defence said no). Native review review-6b09ad1ed9509b9c found R1-001 (browser
  tray action used the cached key), R1-002/R4-002 (proof.ok vs combined trust; cached gate on grants), R3-001/R4-001
  (os.getuid on Windows), R3-002 (key in error messages) → corrected in 3e5fea8 (verifyKey returns the combined ok,
  every grant takes a fresh proof, browser opening re-verifies, all logs pass redactToken, POSIX-only uid checks);
  targeted validator approved; authority burned. Follow-ups: R3-003 path-prefixed daemonUrl for /auth/proof, R3-004
  stdout/in-container assertion missing in the never-prints test, N2 mkdir default mode warning.
- **L7** (T2 checks at 4fc94b0): independent verification → S5 met, S3 unmet: F1 blocker — engine_home.with_home_flag
  drops GS_DOT_ENGINE_HOME when the engine command is neither gentle-shell nor pi (e.g. `node cli.js`), so the engine
  never sees credentials the helper wrote. Advisories: send on closed socket after close; web/app.js:991 `flow` not
  defined in promptForm; accountLink accepts any URL scheme; helper not closed if sending login fails; auth_list/logout
  awaited inline. auth.json 0600 not checked live (guard blocked the path; SDK creates it 0600). Native review
  review-3daa5d0f63ab194d → R3-001/R4-001 (close() cancelled the lock-owning task / unshielded restart) corrected in
  3cbb2e9; approved, authority burned. Advisories: R1-001 log injection via providerId, R1-002 auth_list flood,
  R3-002 logout without the lock, R3-003 non-string type crashes the WS, R3-004 repo path with spaces, R4-002 stale
  flow after reconnect, R4-003 inline awaits, R4-004 no cancel button.
- **L8** (T2 closed): fix pass 992be67 (PI_CODING_AGENT_DIR in the engine env for any wrapper, refusal of a conflicting
  home flag, non-string WS type, promptForm, http(s)-only account links, Cancelar + flow reset on reconnect, %r log
  fields, helper closed on failed start). Independent re-verification: S3 met, S5 met, F1 and all six advisories
  fixed (live: engine child env carried the temp home; fake-key sign-in made 41 openai models appear; key in no log).
  Native review review-152bec4ca1140769 approved, authority burned. Carried into T3: home_conflict does not scan after
  `--` (gentle-shell -- --agent-dir /other slips through) and compares unresolved paths (relative/symlink false
  refusal). auth.json mode in the temp home seen as -rw------- (guard blocked a direct stat).
- **L9** (T3): writer ran the image live (build 2m31s, /health, 401/200, key 0600 and absent from docker logs, CPU
  Whisper, ws_smoke transcription, fake-key sign-in in the volume home → 41 openai models, Electron attach selftest
  ok). Engine in the container is plain `pi` (gentle-shell on a fresh home took 10 s and hit EACCES installing
  companions). Independent verification (082a163): S5 met; S4/S1 unverified live — image build failed in the
  verifier's isolated HOME on Docker's `pass` credential helper (environment, not code); static checks passed.
  Finding: launcher printed the `#token=` URL to stdout even when redirected → fixed in b88092e (tty only; RED:
  redirected file had the key, GREEN: 0). Also GPU compose comment names the service, uid docs. Native review
  review-52dd10b12c70d61f blocked: reviewer model opencode-go returned 401 api_key_expired (user must renew the key).
  GPU profile not runnable here (no nvidia runtime).
- **L10** (T3 live checks in the user's real environment, parent-run at b88092e, project gsdot-live, port 4440):
  docker up (stdout to a file) exit 0, file without the key; /health 200, /api/status 401/200, foreign Origin 403;
  container uid 1000 (app); host config dir 700 and token 600 owned by the user; key absent from docker logs;
  transcription works on CPU `base` (quality and lag ~4 s worse than host GPU `small`), translation errors with
  "No API key found" until an account is signed in; «Cuentas»: mode private, 44 providers, fake openai key sign-in
  ok (secret prompt), 41 openai models listed, fake key absent from logs; down + up keeps the same key and the
  signed-in provider, no Whisper re-download; Electron attach selftest ok (proof verified, local /proc defence
  not visible as expected, camera denied, navigation and popups blocked); cleanup left no containers or volumes.
  Not independent proof; GPU profile still unexercised; native review still blocked on the expired opencode-go key.
- **L11** (T3 closed): with the renewed opencode-go key, native review review-719d73901e2f67fb found R4-001 (GPU stage
  pip path; RED: build failed "No such file … requirements-gpu.txt") → fixed in ae85f94 (GREEN: gpu target builds in
  10 min, CUDA libs import; still not run on a GPU here). The user's panel lost its key after a fresh page load →
  e01ef7e: the desktop panel asks the shell (preload requestKey) to re-prove the daemon and reload with #token=, and
  the web takes a key from a hashchange (verified with the real Electron app on a side port). The range changed scope
  → user authorized recover to review-4c0f9c82246ed188, which found R4-001 (auto-attach ignored GS_DOT_URL and could
  not fall back) → fixed in 9c0d76b (three branches checked with stub docker/curl/npm); targeted validator approved,
  authority burned. Follow-ups: GS_DOT_ALLOWED_ORIGINS JSON list broken by the launcher's comma append; RuntimeError
  on a symlink loop in engine_home; docker logs/down require full prepare; entrypoint chmod error silenced.
  Independent live verification of S4/S1 not obtained (verifier's isolated HOME cannot use Docker's credential
  helper); parent-run live checks in L10 passed.
