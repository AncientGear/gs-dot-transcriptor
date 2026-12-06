# Desktop real-time transcriber (gs-dot)

Second iteration of gs-dot-transcriptor: the daemon and engine move to the host (Docker becomes optional server mode),
transcription becomes streaming on the local GPU, an Electron overlay opens over any app like Gentle Dot, and the
translation model is chosen inside the dot. Baseline: commit 2f28b17 (web transcriber, per-utterance pipeline).

## Specs

- **S1** — User: "como podemos hacer para que funcione tambien claude-bridge?"
  Decision (L5): the daemon and the Gentle Shell engine run on the host with the user's own Gentle Shell home, so
  `claude-bridge/*` models work exactly as in the user's terminal. Docker stays as an optional server mode.
- **S2** — User: "la traduccion empieza despues de varios minutos, pero necesito que sea real-time ocn pocos ms de diferencia"
  Evidence (L3): audio was accepted while the Whisper model was still downloading, a concurrent second model load
  failed, and transcription only ran per utterance after a pause (up to 12 s).
  Required behavior: transcription streams partial text while the person speaks and commits stable text; translation
  starts on each stable fragment and streams; the app never accepts audio it cannot process (no hidden backlog of
  minutes); the model loads once.
- **S3** — User: "la idea es poder ver la transcripcion y traduccion como un modal para no tener que regresar a una pantalla, prefiero que siga el proceso de gentle-dot que lo puedas abrir"
  Decision (L5): an Electron desktop app, opened like Gentle Dot (global shortcut / tray), shows transcription and
  translation in a floating panel over whatever the user is doing, with play/pause/stop inside it.
- **S4** — User: "tambien la parte de elegir el modelo, no debe ser a través de una env, debe ser a través de una configuración dentro del dot"
  The translation model is chosen from a settings view inside the dot, listing the engine's available models; the
  choice applies without restarting and persists across restarts. No environment variable is needed to pick it.
- **S5** — Decisions (L5): host daemon with Docker optional; Electron; local Whisper on the GPU (GTX 1650, 4 GB).
- **S6** — Preserved from the baseline request (L1): "que este asistente le puieda dar a play/pause/stop con la idea que escuche, me transcriba lo que estoy escuchando y aparte lo vaya escribiendo en un tipo modal para que lea tanto lo que se está transcribiendo como la traducción en un idioma seleccionado, por el momento manejemos dos, ingles y español"

## Tasks

| ID | Specs | Route | Commit |
| :-- | :-- | :-- | :-- |
| T1 | S2, S5 | inline: prove faster-whisper on CUDA in the venv, pick model + compute type (done, L6) | — |
| T2 | S2, S6 | writer: streaming STT (partials/finals) on GPU, incremental translation, readiness gate, single model load, bounded backlog, WS protocol + web rendering | ce79a05 (L9) |
| T3 | S3, S5, S6 | writer (parallel with T2): Electron app in `desktop/`: tray, global shortcut, always-on-top overlay, starts/attaches the host daemon, Linux system-audio capture | e9bdcf7, 1d9e47f, 871eb87, ffffa0e (L7, L8) |
| T4 | S4, S1, S3 | writer after T2: persisted settings store, engine model list + live switch via RPC, settings view in the dot; desktop integration in web (L7) | 7c603c4 (L10) |
| T5 | S1, S5 | inline: host launcher, Docker as server mode, README/docs | see L11 |

## Log

- **L1** (original request): "ubicas gentle-dot? quiero hacer algo parecido, usar las mismas ideas, de tener un agente que se pueda abrir desde un docker y tenerlo como tu asistente, pero la diferencia que quiero hacer, es que este asistente le puieda dar a play/pause/stop con la idea que escuche, me transcriba lo que estoy escuchando y aparte lo vaya escribiendo en un tipo modal para que lea tanto lo que se está transcribiendo como la traducción en un idioma seleccionado, por el momento manejemos dos, ingles y español"
- **L2** (this iteration, verbatim):
  1. "como podemos hacer para que funcione tambien claude-bridge?"
  2. "la traduccion empieza despues de varios minutos, pero necesito que sea real-time ocn pocos ms de diferencia"
  3. "la idea es poder ver la transcripcion y traduccion como un modal para no tener que regresar a una pantalla, prefiero que siga el proceso de gentle-dot que lo puedas abrir"
  4. "tambien la parte de elegir el modelo, no debe ser a través de una env, debe ser a través de una configuración dentro del dot"
- **L3** (evidence, container logs 2026-12-06): model download started 15:02:12; play at 15:03:25 while loading;
  second concurrent load failed (`IncompleteSnapshotError`, DNS); first transcriptions 15:04:38; every translation failed
  with `Encountered invalidated oauth token for user` (OAuth token copied into the container was rotated by the host).
- **L4** (latency framing given to the user): "few ms" is not physically reachable (a word must be heard; an LLM needs
  hundreds of ms to its first token). Target communicated: partial transcript ~0.5–1 s behind speech, translation
  ~1–2 s behind, streaming.
- **L6** (T1 evidence, GTX 1650, ctranslate2 4.9.2, CUDA libs from pip `nvidia-cublas-cu12` + `nvidia-cudnn-cu12==9.*`,
  which must be on the loader path before ctranslate2 loads, e.g. LD_LIBRARY_PATH=<site-packages>/nvidia/cublas/lib:<site-packages>/nvidia/cudnn/lib):
  `small/int8_float16` load 0.7 s (cached), transcribe 1 s / 3 s / 11 s of audio in 0.42 / 0.44 / 0.50 s;
  `small/float16` ~1.4–1.5 s; `distil-large-v3/int8_float16` ~1.75 s. Decision: `small` + `int8_float16` on CUDA,
  re-transcribing a rolling window every ~0.6 s is affordable.
- **L7** (T3 result): Electron 45 app in desktop/ (shortcut Control+Alt+Space, tray, always-on-top frameless overlay
  loading `/?shell=desktop`, attach-or-spawn daemon, `window.gsDot = {platform, hide(), quit()}`). Linux system audio:
  Electron loopback is Windows-only and Chromium lists no monitor sources, so the shell creates a PipeWire virtual
  source "GS Dot system audio" (pw-loopback of the default sink monitor), captured with getUserMedia (measured RMS 0.0104
  with a tone). Web work moved to T4: input-device picker that includes that source (desktop/README.md "Lo que la UI web
  tiene que cambiar"), a hide-panel button via `window.gsDot.hide()`, and a compact layout for `?shell=desktop` where the
  window itself is the panel.
- **L8** (T3 native review): lineage review-eace300fa27952b5 found R1-001 (unauthenticated port origin gets media
  permission), R4-DAEMON-RACE, R4-ORPHAN-START → corrected in 1d9e47f; user authorized recover (scope_changed) to
  review-1c6946d0e52662e8, which found R1-001 (TOCTOU after start), R4-001 (daemon starting but unbound), R4-002
  (pw-loopback spawn error), R4-003 (unbounded spawnSync) → corrected in 871eb87; targeted validator rejected only the
  1 s trust cache → lineage ESCALATED (native_stop_required, terminal). Cache removed afterwards in ffffa0e. Independent
  verifier: unavailable (model error), not retried. Non-blocking follow-ups: R1-002 (generic 'media' also covers camera),
  R1-003 (selftest temp files), R4-005 (second quit bypasses SIGKILL fallback).
- **L9** (T2 result): streaming LocalAgreement-2 on GPU (small/int8_float16), partial/segment/translation{ids}
  protocol, coalesced translation, readiness gate; 46 tests. Measured on jfk.pcm at 1×: first partial 1.6 s, partials
  ~1.0–1.6 s behind speech, translation ~1.5 s after its line commits, 2.0–3.6 s after the audio. Verified in Chromium.
- **L10** (T4 result): settings store ~/.config/gs-dot/settings.json (0600, atomic), /api/models, GET|PUT
  /api/settings, live set_model over RPC, saved model re-applied on engine restart; 263 models listed, 16
  claude-bridge/*; claude-bridge/claude-haiku-5-5 translates (mean +3.5 s), opencode-go/claude-haiku-5-5 mean +2.1 s.
  Web: shell compact panel, device picker with "GS Dot system audio", gear settings. 67 tests. Verified in Chromium.
- **L11** (T5 result): scripts/gs-dot.sh (setup idempotent, GPU reqs when nvidia-smi works, opens Electron; selftest
  ok through the launcher); compose.yaml documented as optional server mode with streaming env names; README rewritten.
- **L12** (verification): independent gentle-ai-verify for Risk item 2 launched twice (T3 and final), both failed
  with "assistant reported an error (unavailable)"; not retried. Independent proof for the desktop security surface is
  MISSING. Evidence available: parent-run checks (impostor refused, replacement after verify → untrusted, Docker port
  refused, no orphan, no double spawn) and the Electron selftest ok=true.
- **L13** (verification, retry after user switched the verifier model): gentle-ai-verify at f7a59c9 → S3 pass,
  S5 pass (desktop part), S6 pass (shell part); no blocker. Probes: own daemon spawned/trusted/stopped; second instance
  attaches; impostor refused; replaced listener → untrusted; Docker 4318 refused; selftest ok=true; nothing left
  running. Advisories: (1) no will-navigate/setWindowOpenHandler — foreign page can sit in the overlay but gets no
  permissions or effective IPC; (2) selftest-mode startup timeout exits via app.exit and orphans the spawned daemon;
  (3) 'media' also grants camera (R1-002); (4) selftest writes to the real ~/.config/gs-dot-desktop.
- **L5** (user decisions): daemon "En el host, Docker opcional (recomendado)"; overlay "Electron"; STT "Whisper local en GPU (recomendado)".
