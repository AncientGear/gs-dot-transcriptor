# Transcription quality: two-pass streaming (gs-dot)

The streaming pipeline (odd/tasks/desktop-realtime.md T2, LocalAgreement-2 over short windows) transcribes much worse
than the same model on whole utterances. Fix the pipeline, keep Whisper `small` on the GPU.

## Specs

- **S1** — User (L1): "tengo una pregunta, si lo veo mejor, el detalle está en que la transcripcion no está tan buena,
  existen formas de mejorarlo? o es por el modelo?" → then "adelante" (measure) and "adelante, vamos a revisar"
  (implement the recommendation in L3).
- **S2** — Two passes: the live partial keeps updating while speech goes on (as today); when an utterance/line is
  closed (pause, sentence end, or the window cap), its whole audio span is re-transcribed once with `beam_size=5`
  (temperature 0, same language) and that text replaces the committed line; the client sees the corrected line.
- **S3** — Translation uses the final (second-pass) text only, never the first-pass fragments.
- **S4** — Anti-hallucination: no transcription pass on less than ~1 s of new speech; drop segments Whisper marks as
  no-speech / very low avg logprob / high compression ratio; drop typical garbage (runs of single letters with hyphens
  like "A -S -P -L", lines entirely in capitals that the final pass does not confirm).
- **S5** — Measurable: a repo benchmark script reproduces L2's streaming measurement (WER and lag of the committed lines
  through the real daemon at 1x, English JFK + Spanish MINDS-14 clips) so before/after can be compared; target: English
  streaming WER close to the offline result (0 %), Spanish not worse than offline + a few points, confirmed-line lag
  growing by at most ~1 s.
- **S7** — Lower perceived lag (L6/L7): a closed line shows at once with its first-pass text as a new `provisional`
  message (`{type, id, text, lang, start, end}`), not translated; the final pass runs in its own queue, off the live
  worker, and its `segment` (same id) replaces the provisional text in place; translation still uses only the final
  text (S3); `stop` reports idle only after every pending final and its translation. Old clients that ignore
  `provisional` keep working on `segment` alone.
- **S6** — Preserve: play/pause/stop, EN/ES, partial/segment/translation protocol (clients keep working), readiness gate,
  coalesced translation, host and Docker modes, all existing tests.

## Tasks

| ID | Specs | Route | Commit |
| :-- | :-- | :-- | :-- |
| T1 | S1–S6 | writer: benchmark script first (baseline numbers), then two-pass + filters, tests, re-run benchmark | 6b52342, b2058a9, 21cf53c |
| T2 | S7, S2, S3, S5, S6 | inline: final-pass queue off the live worker, `provisional` message, web in-place replace, bench/ws_smoke report both lags | e74030b, 993c977, 67d9241 |

## Log

- **L1** (user, verbatim): "tengo una pregunta, si lo veo mejor, el detalle está en que la transcripcion no está tan
  buena, existen formas de mejorarlo? o es por el modelo?" — "adelante" — "adelante, vamos a revisar".
- **L2** (benchmark, GTX 1650, int8_float16). Offline whole-file WER: small EN 0 % / ES 26.3 % (beam5 25.8 %), pass
  0.44–0.55 s; medium EN 0 % / ES 25.8–25.3 %, pass 1.1–1.4 s; large-v3-turbo EN 0 % / ES 26.3–25.3 %, pass 1.8–1.9 s.
  Streaming (real daemon, 1x): small EN 36.4 % / ES 30.3 %, lag mean 2.1–3.0 s, max 9.7 s; medium EN 54.5 % / ES 34.3 %,
  lag 3.2–4.7 s; large-v3-turbo EN 59.1 % / ES 27.8 %, lag 5.0–6.1 s. Observed garbage: "NOT WHAT YOUR COUNTRY CAN DO FOR
  YOU! A -S -P -L -A -T -Y...", "And -", an inserted "El presidente". ES = 8 MINDS-14 es-ES phone clips (101 s, 8 kHz,
  spontaneous; reference transcripts are noisy — compare models/pipelines relatively). EN = whisper's jfk.flac.
  WER: lowercase, punctuation stripped (keep áéíóúüñ), word Levenshtein.
- **L3** (decision): keep `small`; two passes (final whole-utterance beam5 replaces the line) + anti-hallucination
  filters; bigger models make streaming worse on this GPU, so no Whisper model picker for now.
- **L4** (T1 result, 6b52342): two passes + anti-hallucination + VAD tail fixes (two pre-existing VAD bugs truncated
  every utterance's end) + scripts/bench_stream.py. 178 tests. Benchmark small: EN streaming WER 27.3–36.4 % → 0.0 %;
  ES 30.8 % → 27.8–33.3 % (offline 25.8 %, run-to-run variance ~±3 points); lag EN mean 1.24–1.48 → 2.36–2.68 s,
  ES mean 1.74 → 2.30–2.75 s, ES max 4.0 → 4.9–8.6 s (final pass of a long line queues behind the window). S5 lag target
  (≤ ~1 s growth) met on ES mean, slightly exceeded on EN mean (+1.1–1.4 s) and on ES worst case. Behaviour change for
  review: commas/colons/ellipsis no longer close a line (only . ? !). medium still too slow in streaming (5.7 s mean).
- **L5** (review + fixes): native review review-29bef748368ee368 found R3-001 (batch span), R3-002/R4 (final-pass error
  lost the line), R3-003 (tail-only final replaced an over-window line) → fixed in b2058a9; targeted validator accepted
  them but rejected a correction regression (kept first-pass lines did not advance _heard_until / _finals) → lineage
  ESCALATED (terminal). Regression fixed afterwards in 21cf53c with a test (181 tests), outside the review.
  Benchmark small after 21cf53c (3 runs): EN 0.0 % (lag 2.67–2.73 / 3.06–3.12 s); ES 38.9 / 32.3 / 28.3 % (lag mean
  2.5–3.5 s, max 7.4–8.3 s). At b2058a9: ES 33.8 / 35.4 %. ES is not reliably better than the one-pass baseline
  (30.8 %) and varies ±5 points run to run; lag growth exceeds the ~1 s target. Open: run the final pass off the live
  worker (R4-final-hol) to cut lag; ES test audio is 8 kHz phone speech, not the user's use case.
- **L6** (parent finding): moving the final pass off the live worker alone barely cuts lag — one Whisper instance with a
  threading lock (backend/app/stt/local_whisper.py:41) serialises live and final passes anyway; what cuts the lag the
  user sees is showing the line immediately and correcting it in place.
- **L7** (user decision): "Línea provisional + corrección (recomendado)".
- **L8** (T2 result): `provisional` message + final pass in its own worker (`_final_q`; pause and stop join it),
  web replaces the provisional row in place, bench reports final and visible lag, ws_smoke prints PRV. 184 tests
  (3 new, RED on the base session.py). Benchmark small, GTX 1650, 2 runs: EN WER 0.0 % / 0.0 %, final lag 2.57 / 2.20 s,
  visible lag 2.03 / 1.55 s; ES WER 29.3 % / 27.3 %, final lag mean 2.29 / 1.96 s (max 8.45 / 4.62), visible lag mean
  1.73 / 1.35 s (max 8.45 / 4.05). Before (L5): EN lag 2.67–3.12 s, ES mean 2.5–3.5 s, max 7.4–8.3 s; one-pass
  baseline ES 1.74 s. Web rendering of `provisional` not checked in a browser yet.
- **L9** (T2 review + verify): native review review-4c14bc36209e3cd9 found R3-001/R4-001 (a provisional row could be
  left without its segment) → 993c977 (`_FinalJob.shown`, a shown line always gets its segment; test for an
  unconfirmed all-caps line); targeted validator approved, authority burned. Independent verification (on e74030b):
  S2, S3, S5 met; S6 unmet — **F1** blocker: web/app.js addSegment replaces any existing `rows.get(id)`, but after a
  reconnect a new session restarts ids at 1, so a new provisional/segment overwrites an old committed row and its
  translation (baseline appended a new row); **F2** blocker: close() cancels the workers while stop()/pause await
  `_final_q.join()`; queued final jobs never get task_done, so stop() hangs forever (baseline completed).
  Advisories: F3 sustained backlog skips the final pass (safe fallback); F4 pre-existing start-while-stopping;
  F5 ws_smoke summary lacks the provisional lag aggregate.
- **L10** (F1/F2/F5 fixed, 67d9241): `close()` drains every queued `_stt_q`/`_final_q`/`_tr_q` item with
  `task_done()` after cancelling the workers, so `stop()`/`pause()` awaiting `join()` never hangs (F2); web
  clears the `rows` id map on a new-session `hello` (old rows stay visible) and `addSegment` only replaces a
  row still `provisional`, otherwise appends (F1); `ws_smoke.py` summary prints `provisional lag` next to
  segment/translation lag (F5). RED on fce6c8e: new `test_close_with_queued_final_jobs_never_leaves_stop_hanging`
  failed with `close() left stop() awaiting _final_q.join() forever` (session.py:193); GREEN: focused test
  passed, full suite `186 passed`. `node --check web/app.js` OK; throwaway Node probe under $TMPDIR passed:
  reconnect (old committed row 1 + translation untouched, new provisional/segment id 1 appends and replaces
  its own row), normal provisional→segment in-place, clear button.
- **L11** (T2 closed): native review review-433c0650baa98638 on 67d9241..c7ba44d approved, authority burned.
  Independent re-verification: S7 met, S6 met; F2 probes 6/6 pass (fail 5/6 on fce6c8e), web probe C1–C8 pass
  (C2 fails on fce6c8e), 186 tests. Advisories: a duplicate segment for a committed id now appends (unreachable
  from the server); the copy button omits rows from a previous session after a reconnect. Not done: a real
  browser check of the provisional styling; Spanish benchmark with realistic (non-phone) audio.
