// GS Dot transcriptor — browser side.
// Captures audio (microphone or a shared tab/screen), streams 16 kHz PCM16 to
// the backend over a WebSocket, and renders transcript + translation side by
// side in a non-modal captions dialog.

const $ = (id) => document.getElementById(id);
const ui = {
  chipWs: $('chip-ws'), chipStt: $('chip-stt'), chipTr: $('chip-tr'),
  play: $('btn-play'), pause: $('btn-pause'), stop: $('btn-stop'),
  miniToggle: $('mini-toggle'), miniStop: $('mini-stop'),
  sourceLang: $('source-lang'), targetLang: $('target-lang'), swap: $('swap'),
  meter: $('meter'), status: $('status'), live: $('live'),
  captions: $('captions'), panel: $('panel'),
  linesSrc: $('lines-src'), linesDst: $('lines-dst'), empty: $('empty'),
  srcTag: $('src-tag'), dstTag: $('dst-tag'),
  pip: $('btn-pip'), copy: $('btn-copy'), clear: $('btn-clear'),
};

const LANG_LABEL = { en: 'EN', es: 'ES' };

// ---------------------------------------------------------------- state
let ws = null;
let state = 'idle'; // idle | listening | paused | stopping (mirrors the server)
let sttReady = false; // the play button stays disabled until the STT model is loaded
let capture = null; // { stream, ctx, node }
const rows = new Map(); // segment id -> { src: <li>, dst: <li> }
let partialRow = null; // { id, src: <li>, dst: <li> } the line being spoken

// ---------------------------------------------------------------- socket
function connect() {
  const url = new URL('ws', location.href);
  url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
  ws = new WebSocket(url);
  ws.binaryType = 'arraybuffer';
  setChip(ui.chipWs, 'starting');

  ws.addEventListener('open', () => setChip(ui.chipWs, 'ready'));
  ws.addEventListener('message', (e) => onServer(JSON.parse(e.data)));
  ws.addEventListener('close', () => {
    setChip(ui.chipWs, 'error');
    if (capture) teardownCapture();
    setState('idle');
    say('Conexión perdida. Reintentando…');
    setTimeout(connect, 1500);
  });
}

function send(msg) {
  if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
}

function onServer(msg) {
  switch (msg.type) {
    case 'hello':
      applyEngines(msg);
      break;
    case 'state':
      setState(msg.state);
      if (msg.state === 'idle') teardownCapture();
      break;
    case 'partial':
      updatePartial(msg);
      break;
    case 'segment':
      addSegment(msg);
      break;
    case 'translation_delta':
      appendTranslation(msg);
      break;
    case 'translation':
      setTranslation(msg);
      break;
    case 'error':
      if (msg.scope === 'translate' && (msg.ids || msg.id != null)) markTranslationError(msg);
      else say(`Error: ${msg.message}`);
      if (msg.scope === 'stt' && msg.code) {
        // The server refused to start: keep the button disabled and keep polling.
        sttReady = false;
        updateTransport();
        setTimeout(refreshStatus, 1000);
      }
      break;
  }
}

function applyEngines(status) {
  const wasReady = sttReady;
  sttReady = status.stt.status === 'ready';
  setChip(ui.chipStt, status.stt.status, status.stt.name);
  setChip(ui.chipTr, status.translator.status, status.translator.name);
  ui.play.classList.toggle('loading', !sttReady);
  updateTransport();
  if (status.stt.status === 'loading') {
    // The local model may still be downloading; poll until it is ready.
    if (state === 'idle') say('Cargando modelo de transcripción…');
    setTimeout(refreshStatus, 1000);
  } else if (status.stt.status === 'error') {
    say('El modelo de transcripción no está disponible.');
  } else if (!wasReady && state === 'idle') {
    say('Listo.');
  }
}

async function refreshStatus() {
  try {
    const status = await (await fetch('api/status')).json();
    applyEngines(status);
  } catch { /* the socket handler reports connectivity */ }
}

function setChip(chip, status, title) {
  chip.dataset.status = status;
  if (title) chip.title = `${title} · ${status}`;
}

// ---------------------------------------------------------------- capture
async function openStream(kind) {
  if (kind === 'mic') {
    return navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: false, noiseSuppression: true, autoGainControl: true },
    });
  }
  // Tab/screen audio. Chrome needs video in the request; we drop it right away.
  const stream = await navigator.mediaDevices.getDisplayMedia({
    video: true,
    audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
    systemAudio: 'include',
    selfBrowserSurface: 'exclude',
  });
  stream.getVideoTracks().forEach((t) => { t.stop(); stream.removeTrack(t); });
  if (stream.getAudioTracks().length === 0) {
    throw new Error('No se compartió audio. Vuelve a intentarlo y activa «Compartir audio».');
  }
  return stream;
}

async function startCapture() {
  const kind = document.querySelector('input[name="source"]:checked').value;
  const stream = await openStream(kind);
  const ctx = new AudioContext();
  await ctx.audioWorklet.addModule('pcm-worklet.js');
  const source = ctx.createMediaStreamSource(stream);
  const node = new AudioWorkletNode(ctx, 'pcm-worklet');
  node.port.onmessage = ({ data }) => {
    ui.meter.style.inlineSize = `${Math.min(100, Math.round(data.level * 140))}%`;
    if (state === 'listening' && ws?.readyState === WebSocket.OPEN) ws.send(data.pcm);
  };
  source.connect(node); // not connected to the speakers: no echo of what you hear
  // If the user stops sharing from the browser's own bar, stop cleanly.
  stream.getAudioTracks()[0].addEventListener('ended', () => doStop());
  capture = { stream, ctx, node };
}

function teardownCapture() {
  if (!capture) return;
  capture.stream.getTracks().forEach((t) => t.stop());
  capture.node.port.onmessage = null;
  capture.ctx.close();
  capture = null;
  ui.meter.style.inlineSize = '0%';
}

// ---------------------------------------------------------------- transport
async function doPlay() {
  if (state === 'paused') {
    await capture?.ctx.resume();
    send({ type: 'resume' });
    return;
  }
  if (state !== 'idle') return;
  if (!sttReady) {
    say('Cargando modelo de transcripción…');
    refreshStatus();
    return;
  }
  try {
    say('Pidiendo acceso al audio…');
    await startCapture();
  } catch (err) {
    teardownCapture();
    say(err.name === 'NotAllowedError' ? 'Permiso denegado.' : err.message);
    return;
  }
  send({ type: 'start', targetLang: ui.targetLang.value, sourceLang: ui.sourceLang.value });
  if (!ui.captions.matches(':popover-open') && !pipWindow) ui.captions.showPopover();
}

async function doPause() {
  if (state !== 'listening') return;
  send({ type: 'pause' });
  await capture?.ctx.suspend();
}

function doStop() {
  if (state === 'idle' || state === 'stopping') return;
  // Release the device now; the server finishes what it already heard and replies "idle".
  if (capture) capture.stream.getTracks().forEach((t) => t.stop());
  send({ type: 'stop' });
}

function setState(next) {
  state = next;
  ui.live.dataset.state = next;
  if (next !== 'listening') clearPartial();
  updateTransport();
  say({
    idle: sttReady ? 'Listo.' : 'Cargando modelo de transcripción…',
    listening: 'Escuchando…',
    paused: 'En pausa. Lo que suene ahora no se transcribe.',
    stopping: 'Terminando lo pendiente…',
  }[next] ?? next);
}

// One place decides what the transport allows: ▶ needs a ready STT model and
// stays disabled while listening, so audio is never queued behind the model.
function updateTransport() {
  const busy = state === 'listening' || state === 'stopping';
  ui.play.disabled = busy || !sttReady;
  ui.play.querySelector('.label').textContent = state === 'paused' ? 'Continuar' : 'Escuchar';
  ui.play.title = sttReady ? '' : 'Cargando el modelo de transcripción…';
  ui.pause.disabled = state !== 'listening';
  ui.stop.disabled = state === 'idle' || state === 'stopping';
  ui.miniStop.disabled = ui.stop.disabled;
  ui.miniToggle.textContent = state === 'listening' ? '❚❚' : '▶';
  ui.miniToggle.disabled = state === 'stopping' || (!sttReady && state !== 'listening');
  for (const el of document.querySelectorAll('input[name="source"]')) el.disabled = state !== 'idle';
}

function say(text) { ui.status.textContent = text; }

// ---------------------------------------------------------------- captions
// A line lives in the DOM while it is being spoken ("partial": the stable
// prefix in normal type plus the volatile tail dimmed) and turns into a
// committed "segment" row when the server closes it at punctuation or a pause.
function langLabel(lang) {
  return LANG_LABEL[lang] ?? (lang && lang !== 'auto' ? lang : '·');
}

function updatePartial({ id, text, stable, lang }) {
  if (!partialRow || partialRow.id !== id) {
    clearPartial();
    ui.empty.hidden = true;
    const src = document.createElement('li');
    src.className = 'partial';
    src.dataset.id = id;
    src.innerHTML = '<span class="lang"></span><span class="text"></span>';
    const dst = document.createElement('li');
    dst.className = 'partial';
    dst.dataset.id = id;
    dst.innerHTML = '<span class="lang"></span><span class="text"></span>';
    dst.querySelector('.lang').textContent = langLabel(ui.targetLang.value);
    ui.linesSrc.append(src);
    ui.linesDst.append(dst);
    partialRow = { id, src, dst };
  }
  partialRow.src.querySelector('.lang').textContent = langLabel(lang);
  const body = partialRow.src.querySelector('.text');
  body.replaceChildren();
  if (stable) body.append(document.createTextNode(text ? `${stable} ` : stable));
  const tail = document.createElement('span');
  tail.className = 'tail';
  tail.textContent = text || '';
  body.append(tail);
  follow();
}

function clearPartial() {
  if (!partialRow) return;
  partialRow.src.remove();
  partialRow.dst.remove();
  partialRow = null;
}

function addSegment({ id, text, lang }) {
  ui.empty.hidden = true;
  if (partialRow && partialRow.id === id) clearPartial();
  const src = document.createElement('li');
  src.dataset.id = id;
  src.innerHTML = '<span class="lang"></span><span class="text"></span>';
  src.querySelector('.lang').textContent = langLabel(lang);
  src.querySelector('.text').textContent = text;

  const dst = document.createElement('li');
  dst.dataset.id = id;
  dst.className = 'pending';
  dst.innerHTML = '<span class="lang"></span><span class="text"></span>';
  dst.querySelector('.lang').textContent = langLabel(ui.targetLang.value);

  rows.set(id, { src, dst });
  ui.linesSrc.append(src);
  ui.linesDst.append(dst);
  follow();
}

// Translations arrive keyed by the line ids they cover: one id normally, or
// several when bursty speech made the server coalesce waiting lines into a
// single request. Only the last id carries the text; the others are marked as
// folded into it so the columns stay aligned.
function groupIds(msg) {
  return Array.isArray(msg.ids) && msg.ids.length ? msg.ids : [msg.id];
}

function appendTranslation(msg) {
  const ids = groupIds(msg);
  const row = rows.get(ids[ids.length - 1]);
  if (!row) return;
  row.dst.querySelector('.text').textContent += msg.delta;
  follow();
}

function setTranslation(msg) {
  const ids = groupIds(msg);
  const last = ids[ids.length - 1];
  for (const id of ids.slice(0, -1)) {
    const merged = rows.get(id);
    if (!merged) continue;
    merged.dst.className = 'merged';
    merged.dst.title = 'Traducida junto con la línea siguiente';
    merged.dst.querySelector('.text').textContent = '⋯';
  }
  const row = rows.get(last);
  if (!row) return;
  row.dst.className = msg.skipped ? 'same' : '';
  row.dst.querySelector('.text').textContent = msg.text;
  follow();
}

function markTranslationError(msg) {
  for (const id of groupIds(msg)) {
    const row = rows.get(id);
    if (!row) continue;
    row.dst.className = 'failed';
    row.dst.querySelector('.text').textContent = `(sin traducción: ${msg.message})`;
  }
}

// Keep the newest line visible unless the reader scrolled up to re-read.
function follow() {
  for (const list of [ui.linesSrc, ui.linesDst]) {
    if (list.dataset.follow !== 'off') list.scrollTop = list.scrollHeight;
  }
}
for (const list of [ui.linesSrc, ui.linesDst]) {
  list.addEventListener('scroll', () => {
    list.dataset.follow = list.scrollHeight - list.scrollTop - list.clientHeight < 80 ? 'on' : 'off';
  });
}

function transcriptText() {
  const lines = [...rows.values()].map(
    ({ src, dst }) => `${src.querySelector('.text').textContent}\n→ ${dst.querySelector('.text').textContent}`,
  );
  if (partialRow) {
    const spoken = partialRow.src.querySelector('.text').textContent;
    if (spoken.trim()) lines.push(`${spoken}\n→ …`);
  }
  return lines.join('\n\n');
}

// ---------------------------------------------------------------- picture-in-picture
// Document PiP (Chromium) floats the captions above every window, so you can
// read them on top of the meeting or video you are listening to.
let pipWindow = null;
if ('documentPictureInPicture' in window) ui.pip.hidden = false;

async function togglePip() {
  if (pipWindow) { pipWindow.close(); return; }
  pipWindow = await documentPictureInPicture.requestWindow({ width: 720, height: 300 });
  for (const sheet of document.styleSheets) {
    const link = pipWindow.document.createElement('link');
    link.rel = 'stylesheet';
    link.href = sheet.href;
    pipWindow.document.head.append(link);
  }
  pipWindow.document.body.classList.add('pip');
  pipWindow.document.body.append(ui.panel);
  ui.captions.hidePopover();
  pipWindow.addEventListener('pagehide', () => {
    ui.captions.append(ui.panel);
    ui.captions.showPopover();
    pipWindow = null;
  });
}

// ---------------------------------------------------------------- wiring
ui.play.addEventListener('click', doPlay);
ui.pause.addEventListener('click', doPause);
ui.stop.addEventListener('click', doStop);
ui.miniToggle.addEventListener('click', () => (state === 'listening' ? doPause() : doPlay()));
ui.miniStop.addEventListener('click', doStop);
ui.pip.addEventListener('click', togglePip);
ui.copy.addEventListener('click', async () => {
  await navigator.clipboard.writeText(transcriptText());
  say('Copiado al portapapeles.');
});
ui.clear.addEventListener('click', () => {
  rows.clear();
  partialRow = null;
  ui.linesSrc.replaceChildren();
  ui.linesDst.replaceChildren();
  ui.empty.hidden = false;
});

function syncLangs() {
  ui.srcTag.textContent = ui.sourceLang.value === 'auto' ? 'auto' : ui.sourceLang.value;
  ui.dstTag.textContent = ui.targetLang.value;
  send({ type: 'config', targetLang: ui.targetLang.value, sourceLang: ui.sourceLang.value });
}
ui.sourceLang.addEventListener('change', syncLangs);
ui.targetLang.addEventListener('change', syncLangs);
ui.swap.addEventListener('click', () => {
  const src = ui.sourceLang.value;
  const dst = ui.targetLang.value;
  ui.sourceLang.value = dst;
  ui.targetLang.value = src === 'auto' ? (dst === 'es' ? 'en' : 'es') : src;
  syncLangs();
});

// Keyboard (outside form controls): Space = play/pause, S = stop.
document.addEventListener('keydown', (e) => {
  if (e.target.closest('input, select, textarea, button')) return;
  if (e.code === 'Space') { e.preventDefault(); state === 'listening' ? doPause() : doPlay(); }
  if (e.key === 's') doStop();
});

setState('idle');
updateTransport();
connect();
