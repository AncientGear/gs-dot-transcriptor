# Interview mode: detect questions and help answer them (gs-dot)

A new mode for live interviews: every final line is checked by the LLM; when it is a question, a third column
«Ayuda» shows key points and a full answer (collapsed) in the language the user picks, using the user's profile/CV
and the recent conversation as context. Builds on main @ 6275e4a.

## Specs

- **S1** — User (L1): "Quiero agregar algo, un modo tipo entrevista, en este modo agregaremos un nuevo apartado el cual
  determinará si es una pregunta o no (LLM) y ayudará a responder, se podrá elegir el idioma en el que se quiera la
  respuesta"
- **S2** — Decisions (L2): context "Mi perfil / CV (recomendado)" + "Lo que se viene hablando"; format "Puntos y respuesta
  desplegable"; trigger "Automático + botón para forzar"; layout "Tercera columna «Ayuda» (recomendado)".
- **S3** — Protocol (parent design, L3), additive (old clients ignore it):
  - client → server: `config` accepts `interview: true|false` and `answerLang: "es"|"en"` (echoed back in the `config`
    reply); `{"type":"assist","id":<segment id>}` forces help for that line (even if not a question).
  - server → client: `{"type":"assist_pending","id":n}` when work starts on a line;
    `{"type":"assist","id":n,"question":"…","points":["…",…],"answer":"…","lang":"es"|"en","forced":bool}` when it is a
    question (or forced); `{"type":"assist_skip","id":n}` when the LLM says it is not a question;
    `{"type":"error","scope":"assist","id":n,"message":"…"}` on failure.
  - Only final `segment` text is used (never provisional/partial). Lines arriving while a request runs are coalesced
    into one follow-up request (same rule as translation), so the backlog cannot grow; translation keeps working.
- **S4** — LLM: one call per (coalesced) line set through the same engine used for translation (Pi/gentle-shell RPC),
  with a strict JSON reply `{"is_question":bool,"question":str,"points":[str],"answer":str}`; context = the profile text
  (if any) + the last lines of the conversation; reply language = `answerLang`. Invalid JSON → one `error` (no crash).
- **S5** — Profile: `PUT /api/settings` accepts `profile` (text, max 20 000 characters, else 400 with a clear message and
  nothing stored) and `answerLang`; `GET /api/settings` returns them; stored in settings.json like the model. The profile
  is never logged.
- **S6** — UI: ⚙ Ajustes gets an «Entrevista» area (toggle, answer language es/en, profile textarea with save); the panel
  shows a third column «Ayuda» only in interview mode: for each line with help, the question, 3–5 bullet points and a
  «Ver respuesta completa» disclosure; a pending state; each transcribed line gets a small «Responder esto» button in
  interview mode that sends `assist`.
- **S8** — Separate engines (L7): "podemos crear un worker o algo para cada apartado?" → decision "Un modelo por apartado
  (recomendado)": translation and assist each get their own engine process (Pi/gentle-shell RPC), so they run in
  parallel; the assist engine starts only when interview mode is on (lazily) and stops when no session uses it; ⚙ gets a
  second model selector «Modelo de la ayuda» (default: same as translation, stored as `assistModel` in settings,
  validated against the engine's model list like the translation model); `/api/status` reports both engines.
- **S7** — Preserve: transcription, translation, provisional/segment flow, desktop app, access-key rules, all tests.

## Tasks

| ID | Specs | Route | Commit |
| :-- | :-- | :-- | :-- |
| T1 | S3, S4, S5, S7 | writer: backend (session assist worker, prompt + JSON parsing, settings), tests | f1dc514 |
| T2 | S3, S6, S7 | writer, parallel with T1 on the S3 protocol: web UI (third column, settings area, force button) | ac87549 |
| T4 | S8, S7 | writer: second engine for assist + assistModel setting + UI selector, tests | 6e53bfa |
| T3 | S1–S7 | inline: README, live check, review, push | — |

## Log

- **L1** (user, verbatim): see S1.
- **L2** (user answers): see S2.
- **L3** (parent): protocol S3 fixed up front so backend and web can be written in parallel.
- **L4** (writer T1): backend S3–S5 implemented; assist and translation share the engine's single run lock (requests serialise in lock order; assist coalesces so at most one follow-up waits), profile/answerLang persist in settings.json and apply to new sessions; backend tests green.
- **L5** (T2, ac87549): Ajustes › «Entrevista» (toggle, answer language es/en, profile with PUT /api/settings and the 400
  message, loaded from GET), `config` carries interview/answerLang, third column «Ayuda» only in interview mode with
  assist_pending / assist (question, bullets, `<details>` «Ver respuesta completa») / assist_skip / error states,
  «Responder esto» on committed rows, reset on reconnect, help included in copy. Layout: at <= 640 px the three columns
  stack as scrollable rows (no horizontal scroll). Headless harness with stubbed WebSocket/fetch: RED 1/8 on the base,
  GREEN 8/8.
- **L6** (T3 live check with the user's real engine, gentle-shell): "Can you tell me about a project you're proud of?"
  → is_question=True, 5 points, question/points in Spanish, uses the profile (11.8 s); "We use Kubernetes for most of
  our services." → is_question=False (9.2 s); "¿Cómo manejarías una caída en producción?" → is_question=True, 5 points
  in English (9.1 s). Every reply parsed as strict JSON. Latency ~9–12 s per line with this model. README gained
  «Modo entrevista» and the protocol rows.
- **L7** (user, verbatim): "podemos crear un worker o algo para cada apartado?" — decision: "Un modelo por apartado
  (recomendado)". Parent note: each engine process costs ~150–200 MB RAM and shares the user's accounts.

- **L8** (writer T4, S8/S7): second engine for assist, created lazily on `config interview:true`/forced assist via the
  same `create_translator(settings)` config (own process), shared across sessions, stopped when no session uses it and
  on daemon shutdown, restarted with the translator after sign-in (same idle rule); the session assist worker uses it
  instead of the translator, so assist and translation overlap. `assistModel` persists in settings.json (null/"" =
  follow translation, validated against the model list like `translatorModel`, live-applied when the assist engine is
  running), `/api/status` reports `assist` (`idle` until started). ⚙ → Entrevista has «Modelo de la ayuda» with
  «Mismo que la traducción». Backend tests: RED 64 failed on base (new session/engine/settings/store tests), GREEN
  215 passed (`cd backend && ../.venv/bin/python -m pytest -q`). `node --check web/app.js` OK; throwaway headless
  harness (stubbed fetch/WebSocket, under `$TMPDIR`) verified the selector uses /api/models, preselects the saved
  value, PUTs `{assistModel: "provider/id"}` / `null`, and shows the 400 error while restoring the saved selection.
- **L9** (writer T4 fix, S8/S7): root cause was twofold. (1) `Engines._assist_desired()` read `self.store.assist_model` unconditionally, so the parent's repro `Engines(Settings())` raised `AttributeError` before `_start_assist_locked` created or logged the second engine; (2) `PiRpcTranslator._read_stdout` awaited `proc.wait()` in its `finally`, so cancelling a reader while the child was still alive hung `asyncio.run` shutdown forever (faulthandler stuck in `_cancel_all_tasks`). The real gentle-shell itself was not the problem: two and three concurrent RPC instances on the same home each started in ~3.0–3.3 s, and `gentle-shell --version --json` while an RPC instance was alive took 0.156 s; no blocking probe/lock runs in engine creation or start (the `engine_home` probe is already in `asyncio.to_thread` in the app lifespan), and the assist/translation locks have no double-take or inverted order. Fix: tolerate a store without `assist_model`, treat an empty saved translator model as unset, never await a live process from a cancelled reader (`_read_stdout` now fails pending RPCs and enqueues `engine_exit` on cancellation/error, and waits only on normal EOF), and close the spawned child on any `BaseException` during `start` (cancellation included). No `pi` binary fallback or shared-engine fallback was needed, so S8 stays as designed. Regression tests: RED 2 failed (unclosed-engine shutdown timed out after 6 s; `Engines(Settings())` assist raised `AttributeError`), GREEN `cd backend && ../.venv/bin/python -m pytest -q` 217 passed. Live with the real gentle-shell (read-only): literal parent scenario `Engines(Settings())` → translator 3.20 s, `ensure_assist()` 3.22 s; parallel real translation + assist → translation 8.82 s, assist 9.97 s (both done, translation finished while assist was still running); both engine PIDs gone after `close()` and no `--mode rpc --no-session` processes left.
