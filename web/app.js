// GS Dot transcriptor — browser side.
// Captures audio (a chosen input device, a shared tab/screen, or the desktop
// shell's system-audio source), streams 16 kHz PCM16 to the backend over a
// WebSocket, and renders transcript + translation side by side.
//
// `?shell=desktop` is the Electron overlay (desktop/README.md): the window is
// the panel, so the compact layout lives in the caption header and there is no
// setup card, no "Abrir subtítulos" step and no popover.

const $ = (id) => document.getElementById(id);
const ui = {
  chipWs: $('chip-ws'), chipStt: $('chip-stt'), chipTr: $('chip-tr'),
  play: $('btn-play'), pause: $('btn-pause'), stop: $('btn-stop'),
  miniToggle: $('mini-toggle'), miniStop: $('mini-stop'),
  sourceLang: $('source-lang'), targetLang: $('target-lang'), swap: $('swap'),
  shellSource: $('shell-source'), shellDevice: $('shell-device'),
  shellSourceLang: $('shell-source-lang'), shellTargetLang: $('shell-target-lang'),
  inputDevice: $('input-device'), deviceHint: $('device-hint'),
  meter: $('meter'), status: $('status'), live: $('live'),
  captions: $('captions'), panel: $('panel'),
  linesSrc: $('lines-src'), linesDst: $('lines-dst'), empty: $('empty'),
  srcTag: $('src-tag'), dstTag: $('dst-tag'),
  pip: $('btn-pip'), copy: $('btn-copy'), clear: $('btn-clear'), close: $('btn-close'),
  settingsBtn: $('btn-settings'), hide: $('btn-hide'),
  settings: $('settings'), settingsClose: $('settings-close'), settingsTabs: $('settings-tabs'),
  modelCurrent: $('model-current'), modelFilter: $('model-filter'),
  modelList: $('model-list'), settingsError: $('settings-error'),
  tabModel: $('tab-model'), tabAccounts: $('tab-accounts'), tabInterview: $('tab-interview'),
  paneModel: $('pane-model'), paneAccounts: $('pane-accounts'), paneInterview: $('pane-interview'),
  accountsList: $('accounts-list'), accountsNote: $('accounts-note'), accountsError: $('accounts-error'),
  interviewEnabled: $('interview-enabled'), interviewLang: $('interview-lang'),
  interviewModel: $('interview-model'),
  interviewProfile: $('interview-profile'), interviewSave: $('interview-save'),
  interviewError: $('interview-error'),
  interviewCv: $('interview-cv'), interviewCvFile: $('interview-cv-file'), interviewCvStatus: $('interview-cv-status'),
  columns: $('columns'), helpSection: $('help-section'), linesHelp: $('lines-help'), helpTag: $('help-tag'),
  authSetup: $('auth-setup'), authPanel: $('auth-panel'),
};

const LANG_LABEL = { en: 'EN', es: 'ES' };
const params = new URLSearchParams(location.search);
const IS_SHELL = params.get('shell') === 'desktop';
const PLATFORM = window.gsDot?.platform ?? null;
const MACOS_VERSION = params.get('macos') || '';
const SYSTEM_AUDIO = /gs dot system audio/i;
const STORAGE = { device: 'gsDot.inputDevice', source: 'gsDot.source' };
const KEY_FILE = '~/.config/gs-dot/token (o $GS_DOT_CONFIG_DIR/token)';
const TOKEN_STORAGE = 'gsDot.token';

// ---------------------------------------------------------------- state
let ws = null;
let state = 'idle'; // idle | listening | paused | stopping (mirrors the server)
let sttReady = false; // the play button stays disabled until the STT model is loaded
let capture = null; // { stream, ctx, node }
let sourceKind = recall('source') === 'mic' ? 'mic' : 'display';
let deviceId = recall('device');
let devices = []; // audioinput devices, labels filled in once permission is granted
let translatorModel = null; // saved choice ("provider/id") or null = engine default
let assistModel = null; // saved assist choice ("provider/id") or null = same as translation
let currentModel = null; // model object the engine reports right now
let models = null; // last /api/models list
const rows = new Map(); // segment id -> { src: <li>, dst: <li> }
let partialRow = null; // { id, src: <li>, dst: <li> } the line being spoken
let interview = false; // interview mode: «Ayuda» column + ask buttons
let answerLang = 'es'; // language requested for help answers (es | en)
let answerLangLoaded = false; // saved settings loaded (so config may override answerLang)
const helpRows = new Map(); // segment id -> { node: <li>, state, data }

// ---------------------------------------------------------------- access key (S2)
// The daemon only talks to clients that hold its key. The browser gets it once
// in `#token=…`, keeps it in sessionStorage for this tab and wipes it from the
// address bar so it does not survive in history, screenshots or a copy/paste.
function takeTokenFromHash() {
  const raw = location.hash.replace(/^#/, '');
  if (!raw) return '';
  const fields = new URLSearchParams(raw);
  const token = fields.get('token') || '';
  if (!token) return '';
  fields.delete('token');
  const rest = fields.toString();
  history.replaceState(null, '', `${location.pathname}${location.search}${rest ? `#${rest}` : ''}`);
  return token;
}

function storedToken() {
  try { return sessionStorage.getItem(TOKEN_STORAGE) || ''; } catch { return ''; }
}

function rememberToken(token) {
  try {
    if (token) sessionStorage.setItem(TOKEN_STORAGE, token);
    else sessionStorage.removeItem(TOKEN_STORAGE);
  } catch { /* private mode: the key then lives only in memory */ }
}

let accessToken = takeTokenFromHash() || storedToken();
rememberToken(accessToken);
// A key delivered later (same page, only the #fragment changes: no reload happens)
// is stored and the page restarts with it.
window.addEventListener('hashchange', () => {
  const token = takeTokenFromHash();
  if (!token) return;
  rememberToken(token);
  location.reload();
});
// A key that was refused must not put us in a reconnect loop; the page waits
// for a new URL with the right key instead.
let authBlocked = !accessToken;

function apiFetch(path, init = {}) {
  const headers = new Headers(init.headers || {});
  if (accessToken) headers.set('Authorization', `Bearer ${accessToken}`);
  return fetch(path, { ...init, headers });
}

function authMissingMessage() {
  return 'Esta página necesita la clave de acceso del dot. Para el panel de escritorio, usá Ctrl+Alt+Space '
    + '(o el ícono de la bandeja). Para el navegador, abrí la URL que imprime el daemon '
    + `o agregá #token=<clave> a la dirección (la clave está en ${KEY_FILE}).`;
}

function authInvalidMessage() {
  return `La clave no coincide. Copia la de ${KEY_FILE} y vuelve a abrir la página con #token=<clave>.`;
}

function showAuth(title, detail) {
  // The detail usually restates the title; never show the same sentence twice.
  const text = detail && !detail.startsWith(title) ? `${title} ${detail}` : (detail || title);
  for (const el of [ui.authSetup, ui.authPanel]) {
    if (!el) continue;
    el.textContent = text;
    el.hidden = false;
  }
  say(text);
  setChip(ui.chipWs, 'error');
  updateTransport();
}

function authFailed(title = 'Clave de acceso rechazada.', detail = authInvalidMessage()) {
  authBlocked = true;
  showAuth(title, detail);
}

function recall(key) {
  try { return localStorage.getItem(STORAGE[key]) ?? ''; } catch { return ''; }
}
function remember(key, value) {
  try { localStorage.setItem(STORAGE[key], value); } catch { /* private mode */ }
}

// ---------------------------------------------------------------- socket
function connect() {
  if (authBlocked) return;
  const url = new URL('ws', location.href);
  url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
  ws = new WebSocket(url);
  ws.binaryType = 'arraybuffer';
  setChip(ui.chipWs, 'starting');

  ws.addEventListener('open', () => {
    // The server sends nothing -- not even the status hello -- until it reads
    // this first message (S2).
    ws.send(JSON.stringify({ type: 'hello', token: accessToken }));
  });
  ws.addEventListener('message', (e) => onServer(JSON.parse(e.data)));
  ws.addEventListener('close', (e) => {
    setChip(ui.chipWs, 'error');
    if (capture) teardownCapture();
    setState('idle');
    if (e.code === 4401) {
      authFailed();
      return; // no reconnect loop: the key is wrong or missing
    }
    if (e.code === 4403) {
      authFailed(
        'Origen no autorizado.',
        'Abre la página desde 127.0.0.1 o localhost (o añade tu origen en GS_DOT_ALLOWED_ORIGINS).',
      );
      return;
    }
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
      setChip(ui.chipWs, 'ready');
      applyEngines(msg);
      // A new daemon session restarts line ids at 1: keep the old rows visible
      // but stop tracking them by id, or a new line would replace an old one.
      rows.clear();
      resetInterviewSession();
      if (answerLangLoaded) {
        sendConfig();
      } else {
        // Keep the daemon's saved answer language until GET /api/settings loads it.
        sendConfig({ includeAnswerLang: false });
        refreshSavedSettings();
      }
      // A reconnect is a new daemon session: the sign-in the old socket started is
      // cancelled server-side, so its flow must not linger in the UI (R4-002).
      if (authFlow) clearFlow();
      // The accounts pane may have been opened while the socket was still down.
      if (!ui.paneAccounts.hidden) requestProviders();
      break;
    case 'settings':
      setTranslatorModel(msg.translatorModel ?? null);
      assistModel = msg.assistModel ?? null;
      renderAssistModels();
      break;
    case 'auth_providers':
      onAuthProviders(msg);
      break;
    case 'auth_event':
      onAuthEvent(msg);
      break;
    case 'auth_done':
      onAuthDone(msg);
      break;
    case 'state':
      setState(msg.state);
      if (msg.state === 'idle') teardownCapture();
      break;
    case 'partial':
      updatePartial(msg);
      break;
    case 'provisional':
      addSegment(msg, { provisional: true });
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
    case 'assist_pending':
      showHelpPending(msg.id);
      break;
    case 'assist':
      showHelp(msg);
      break;
    case 'assist_skip':
      skipHelp(msg.id);
      break;
    case 'error':
      if (msg.scope === 'translate' && (msg.ids || msg.id != null)) markTranslationError(msg);
      else if (msg.scope === 'assist') markHelpError(msg);
      else if (msg.scope === 'auth') showAccountsError(msg.message);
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
  if (status.translator.model) {
    currentModel = status.translator.model;
    updateModelLabel();
    if (!ui.settings.hidden) renderModels();
  }
  ui.play.classList.toggle('loading', !sttReady);
  updateTransport();
  if (status.stt.status === 'loading') {
    // The local model may still be downloading; poll until it is ready.
    if (state === 'idle') say('Cargando modelo de transcripción…');
    setTimeout(refreshStatus, 1000);
  } else if (status.stt.status === 'error') {
    say('El modelo de transcripción no está disponible.');
  } else if (status.translator.modelError) {
    say(`Modelo guardado no disponible: ${status.translator.modelError}`);
  } else if (!wasReady && state === 'idle') {
    say('Listo.');
  }
}

async function refreshStatus() {
  if (authBlocked) return;
  try {
    const res = await apiFetch('api/status');
    if (res.status === 401) { authFailed(); return; }
    const status = await res.json();
    applyEngines(status);
  } catch { /* the socket handler reports connectivity */ }
}

function setChip(chip, status, title) {
  chip.dataset.status = status;
  if (title) chip.title = `${title} · ${status}`;
}

// ---------------------------------------------------------------- capture
function useShellSystemAudio() {
  // Electron on Linux gets no tab audio from getDisplayMedia; the shell
  // publishes the system output as a regular input device instead (L7).
  return IS_SHELL && PLATFORM === 'linux';
}

function usesMacDisplayAudio(kind = sourceKind) {
  // Inside the macOS shell, Electron grants system audio through
  // getDisplayMedia audio loopback (ScreenCaptureKit on macOS 13+; CoreAudio
  // Tap on 14.2+). There is no virtual input device to pick.
  return IS_SHELL && PLATFORM === 'darwin' && kind === 'display';
}

function macosSystemAudioHelp() {
  const settings = 'Ajustes del Sistema → Privacidad y seguridad → Grabación de pantalla y audio del sistema';
  const target = 'Electron (o la terminal desde la que abrís la app)';
  if (Number((MACOS_VERSION.match(/^(\d+)/) || [])[1]) >= 15) {
    return 'En macOS 15+ el selector nativo pide permiso para grabar pantalla y audio del sistema; si lo '
      + `denegaste, activalo para ${target} en ${settings} y reiniciá la app.`;
  }
  return `En macOS 13-14 el audio del sistema necesita macOS 13.0+ y el permiso «Grabación de pantalla y audio `
    + `del sistema» (${settings}); Electron 45 tiene el issue abierto electron/electron#52738 que puede `
    + `dejar el track vacío o terminado. Activalo para ${target}, reiniciá la app y probá de nuevo.`;
}

function captureErrorMessage(err) {
  if (usesMacDisplayAudio() && err?.name === 'NotAllowedError') return macosSystemAudioHelp();
  return err?.name === 'NotAllowedError' ? 'Permiso denegado.' : err.message;
}

function deviceLabel(device, index) {
  if (SYSTEM_AUDIO.test(device.label || '')) return 'GS Dot system audio (salida del sistema)';
  return (device.label || '').trim() || `Micrófono ${index + 1}`;
}

function systemDevice() {
  return devices.find((d) => SYSTEM_AUDIO.test(d.label || '')) ?? null;
}

function renderDevices() {
  if (deviceId && !devices.some((d) => d.deviceId === deviceId)) deviceId = '';
  for (const select of [ui.inputDevice, ui.shellDevice]) {
    if (!select) continue;
    select.replaceChildren();
    const auto = document.createElement('option');
    auto.value = '';
    auto.textContent = useShellSystemAudio() && sourceKind === 'display'
      ? 'GS Dot system audio (automático)'
      : 'Dispositivo predeterminado';
    select.append(auto);
    devices.forEach((device, index) => {
      const option = document.createElement('option');
      option.value = device.deviceId;
      option.textContent = deviceLabel(device, index);
      select.append(option);
    });
    select.value = deviceId;
  }
  const pickerIsRelevant = sourceKind === 'mic' || useShellSystemAudio();
  ui.deviceHint.hidden = pickerIsRelevant;
  updateTransport();
}

// Labels only appear once microphone permission is granted; the desktop shell
// already grants it, so it can unlock them at load without a prompt.
async function refreshDevices({ unlock = false } = {}) {
  const media = navigator.mediaDevices;
  if (!media?.enumerateDevices) return;
  const inputs = async () => (await media.enumerateDevices()).filter((d) => d.kind === 'audioinput');
  let list = await inputs();
  if (unlock && list.some((d) => !d.label)) {
    try {
      const stream = await media.getUserMedia({ audio: true });
      stream.getTracks().forEach((track) => track.stop());
    } catch { /* denied: keep the generic labels */ }
    list = await inputs();
  }
  const seen = new Set();
  devices = list.filter((device) => {
    if (!device.deviceId || seen.has(device.deviceId)) return false;
    seen.add(device.deviceId);
    return true;
  });
  renderDevices();
}

async function openStream(kind) {
  // A microphone benefits from noise suppression and auto gain; system audio
  // is already clean, and the same processing mangles it until Whisper's VAD
  // drops it as "not speech" (same constraints as the tab-capture path below).
  const audioConstraints = ({ raw = false } = {}) => {
    const audio = raw
      ? { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false }
      : { channelCount: 1, echoCancellation: false, noiseSuppression: true, autoGainControl: true };
    if (deviceId) audio.deviceId = { exact: deviceId };
    return audio;
  };

  if (kind === 'mic') {
    return navigator.mediaDevices.getUserMedia({ audio: audioConstraints() });
  }

  if (useShellSystemAudio()) {
    // "Pestaña o sistema" inside the desktop shell: capture the shell's
    // PipeWire virtual source (or the device the user picked) directly.
    const chosen = deviceId || systemDevice()?.deviceId || '';
    try {
      return await navigator.mediaDevices.getUserMedia({
        audio: chosen
          ? { ...audioConstraints({ raw: true }), deviceId: { exact: chosen } }
          : audioConstraints({ raw: true }),
      });
    } catch (err) {
      if (err.name === 'NotAllowedError') throw err;
      throw new Error('No encuentro «GS Dot system audio». ¿Está el shell abierto y PipeWire activo?');
    }
  }

  // Tab/screen audio. Chrome needs video in the request; we drop it right away.
  const stream = await navigator.mediaDevices.getDisplayMedia({
    video: true,
    audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
    systemAudio: 'include',
    selfBrowserSurface: 'exclude',
  });
  stream.getVideoTracks().forEach((t) => { t.stop(); stream.removeTrack(t); });
  const audioTracks = stream.getAudioTracks();
  if (usesMacDisplayAudio(kind) && (audioTracks.length === 0 || audioTracks.every((t) => t.readyState === 'ended'))) {
    // macOS denies System Audio Recording (or is older than 13) by handing back
    // an ended audio track / no audio at all, without an error (README).
    stream.getTracks().forEach((t) => t.stop());
    throw new Error(macosSystemAudioHelp());
  }
  if (audioTracks.length === 0) {
    throw new Error('No se compartió audio. Vuelve a intentarlo y activa «Compartir audio».');
  }
  return stream;
}

async function startCapture() {
  const stream = await openStream(sourceKind);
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
  refreshDevices(); // now the labels are there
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
    say(captureErrorMessage(err));
    return;
  }
  send({ type: 'start', targetLang: ui.targetLang.value, sourceLang: ui.sourceLang.value });
  if (!IS_SHELL && !ui.captions.matches(':popover-open') && !pipWindow) ui.captions.showPopover();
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
  const idle = state === 'idle';
  ui.play.disabled = busy || !sttReady || authBlocked;
  ui.play.querySelector('.label').textContent = state === 'paused' ? 'Continuar' : 'Escuchar';
  ui.play.title = sttReady ? '' : 'Cargando el modelo de transcripción…';
  ui.pause.disabled = state !== 'listening';
  ui.stop.disabled = state === 'idle' || state === 'stopping';
  ui.miniStop.disabled = ui.stop.disabled;
  ui.miniToggle.textContent = state === 'listening' ? '❚❚' : '▶';
  ui.miniToggle.disabled = state === 'stopping' || (!sttReady && state !== 'listening');
  for (const el of document.querySelectorAll('input[name="source"], #shell-source')) el.disabled = !idle;
  ui.inputDevice.disabled = !idle || (sourceKind === 'display' && !useShellSystemAudio());
  ui.shellDevice.disabled = !idle;
}

function say(text) { ui.status.textContent = text; }

// ---------------------------------------------------------------- source and language controls
function setSource(kind, { persist = true } = {}) {
  sourceKind = kind === 'mic' ? 'mic' : 'display';
  if (persist) remember('source', sourceKind);
  for (const input of document.querySelectorAll('input[name="source"]')) input.checked = input.value === sourceKind;
  ui.shellSource.value = sourceKind;
  renderDevices();
}

function sendConfig({ includeAnswerLang = true } = {}) {
  const msg = {
    type: 'config',
    targetLang: ui.targetLang.value,
    sourceLang: ui.sourceLang.value,
    interview,
  };
  if (includeAnswerLang) msg.answerLang = answerLang;
  send(msg);
}

function syncLangs() {
  ui.shellSourceLang.value = ui.sourceLang.value;
  ui.shellTargetLang.value = ui.targetLang.value;
  ui.srcTag.textContent = ui.sourceLang.value === 'auto' ? 'auto' : ui.sourceLang.value;
  ui.dstTag.textContent = ui.targetLang.value;
  sendConfig();
}

for (const input of document.querySelectorAll('input[name="source"]')) {
  input.addEventListener('change', () => { if (input.checked) setSource(input.value); });
}
ui.shellSource.addEventListener('change', () => setSource(ui.shellSource.value));
for (const select of [ui.inputDevice, ui.shellDevice]) {
  select.addEventListener('change', () => {
    deviceId = select.value;
    remember('device', deviceId);
    renderDevices();
  });
}
ui.sourceLang.addEventListener('change', syncLangs);
ui.targetLang.addEventListener('change', syncLangs);
ui.shellSourceLang.addEventListener('change', () => {
  ui.sourceLang.value = ui.shellSourceLang.value;
  syncLangs();
});
ui.shellTargetLang.addEventListener('change', () => {
  ui.targetLang.value = ui.shellTargetLang.value;
  syncLangs();
});
ui.swap.addEventListener('click', () => {
  const src = ui.sourceLang.value;
  const dst = ui.targetLang.value;
  ui.sourceLang.value = dst;
  ui.targetLang.value = src === 'auto' ? (dst === 'es' ? 'en' : 'es') : src;
  syncLangs();
});

if (navigator.mediaDevices?.addEventListener) {
  navigator.mediaDevices.addEventListener('devicechange', () => refreshDevices());
}

// ---------------------------------------------------------------- settings (translation model)
function modelValue(model) {
  return `${model.provider}/${model.id}`;
}

function updateModelLabel() {
  if (currentModel) {
    const { provider, id, name } = currentModel;
    ui.modelCurrent.textContent = name && name !== id ? `${name} (${provider}/${id})` : `${provider}/${id}`;
  } else {
    ui.modelCurrent.textContent = translatorModel || 'modelo por defecto del motor';
  }
}

function showSettingsError(message) {
  ui.settingsError.textContent = message;
  ui.settingsError.hidden = false;
}

function clearSettingsError() {
  ui.settingsError.textContent = '';
  ui.settingsError.hidden = true;
}

function modelOption(value, label, hint, checked) {
  const row = document.createElement('label');
  row.className = 'model';
  const input = document.createElement('input');
  input.type = 'radio';
  input.name = 'translator-model';
  input.value = value;
  input.checked = checked;
  input.addEventListener('change', () => { if (input.checked) applyModel(value || null); });
  const name = document.createElement('span');
  name.className = 'model-name';
  name.textContent = label;
  row.append(input, name);
  if (hint) {
    const small = document.createElement('small');
    small.textContent = hint;
    row.append(small);
  }
  return row;
}

function renderModels() {
  if (!ui.modelList) return;
  const query = ui.modelFilter.value.trim().toLowerCase();
  const groups = new Map();
  for (const model of models ?? []) {
    const haystack = `${model.provider}/${model.id} ${model.name || ''}`.toLowerCase();
    if (query && !haystack.includes(query)) continue;
    if (!groups.has(model.provider)) groups.set(model.provider, []);
    groups.get(model.provider).push(model);
  }

  ui.modelList.replaceChildren();
  if (!query) ui.modelList.append(modelOption('', 'Por defecto del motor', '', !translatorModel));
  for (const provider of [...groups.keys()].sort()) {
    const heading = document.createElement('h3');
    heading.textContent = provider;
    ui.modelList.append(heading);
    for (const model of groups.get(provider)) {
      const hint = model.contextWindow ? `${Math.round(model.contextWindow / 1000)}k` : '';
      ui.modelList.append(
        modelOption(modelValue(model), model.name || model.id, hint, translatorModel === modelValue(model)),
      );
    }
  }
  if (!groups.size) {
    const empty = document.createElement('p');
    empty.className = 'hint';
    empty.textContent = models ? 'Ningún modelo coincide con el filtro.' : 'Cargando modelos…';
    ui.modelList.append(empty);
  }
  renderAssistModels();
}

// The assist model selector in ⚙ → Entrevista reuses the same /api/models list.
function renderAssistModels() {
  if (!ui.interviewModel) return;
  const select = ui.interviewModel;
  const saved = assistModel ?? '';
  select.replaceChildren();
  const same = document.createElement('option');
  same.value = '';
  same.textContent = 'Mismo que la traducción';
  select.append(same);
  const groups = new Map();
  for (const model of models ?? []) {
    if (!groups.has(model.provider)) groups.set(model.provider, []);
    groups.get(model.provider).push(model);
  }
  for (const provider of [...groups.keys()].sort()) {
    const group = document.createElement('optgroup');
    group.label = provider;
    for (const model of groups.get(provider)) {
      const value = modelValue(model);
      const option = document.createElement('option');
      option.value = value;
      option.textContent = model.name && model.name !== model.id ? `${model.name} (${value})` : value;
      group.append(option);
    }
    select.append(group);
  }
  if (saved && ![...select.options].some((option) => option.value === saved)) {
    const option = document.createElement('option');
    option.value = saved;
    option.textContent = saved;
    select.append(option);
  }
  select.value = saved;
}

async function refreshModels() {
  if (authBlocked) return;
  try {
    const res = await apiFetch('api/models');
    if (res.status === 401) { authFailed(); throw new Error('clave de acceso requerida'); }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || data.detail || `HTTP ${res.status}`);
    models = Array.isArray(data.models) ? data.models : [];
    if (data.current) currentModel = data.current;
    updateModelLabel();
    renderModels();
    if (data.error) showSettingsError(`El motor no responde: ${data.error}`);
  } catch (err) {
    models = models ?? [];
    renderModels();
    showSettingsError(`No se pudo leer la lista de modelos: ${err.message}`);
  }
}

async function refreshSavedSettings() {
  if (authBlocked) return;
  try {
    const res = await apiFetch('api/settings');
    if (res.status === 401) { authFailed(); throw new Error('clave de acceso requerida'); }
    const data = await res.json();
    translatorModel = data.translatorModel ?? null;
    assistModel = data.assistModel ?? null;
    applyInterviewSettings(data);
    updateModelLabel();
    renderModels();
  } catch (err) {
    showSettingsError(`No se pudo leer la configuración: ${err.message}`);
  }
}

function setTranslatorModel(value) {
  translatorModel = value || null;
  updateModelLabel();
  if (!ui.settings.hidden) {
    renderModels();
    refreshModels(); // the engine reports its new current model
  }
}

async function openSettings() {
  ui.settings.hidden = false;
  ui.settingsBtn.setAttribute('aria-expanded', 'true');
  ui.modelFilter.value = '';
  clearSettingsError();
  clearInterviewError();
  selectTab('model');
  renderModels();
  await Promise.all([refreshModels(), refreshSavedSettings()]);
}

function closeSettings() {
  ui.settings.hidden = true;
  ui.settingsBtn.setAttribute('aria-expanded', 'false');
}

async function applyModel(value) {
  clearSettingsError();
  ui.modelList.classList.add('busy');
  try {
    const res = await apiFetch('api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ translatorModel: value }),
    });
    if (res.status === 401) { authFailed(); throw new Error('clave de acceso requerida'); }
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.error || body.detail || `HTTP ${res.status}`);
    translatorModel = body.translatorModel ?? null;
    updateModelLabel();
    say(value ? 'Modelo de traducción actualizado.' : 'Usando el modelo por defecto del motor.');
    await refreshModels();
  } catch (err) {
    showSettingsError(err.message);
    renderModels(); // put the selection back on what is actually saved
  } finally {
    ui.modelList.classList.remove('busy');
  }
}

ui.settingsBtn.addEventListener('click', () => (ui.settings.hidden ? openSettings() : closeSettings()));
ui.settingsClose.addEventListener('click', closeSettings);
ui.modelFilter.addEventListener('input', renderModels);
ui.tabModel.addEventListener('click', () => selectTab('model'));
ui.tabAccounts.addEventListener('click', () => selectTab('accounts'));
if (ui.tabInterview) ui.tabInterview.addEventListener('click', () => selectTab('interview'));
if (ui.settingsTabs) {
  ui.settingsTabs.addEventListener('keydown', (e) => {
    const index = TAB_LIST.findIndex((entry) => entry.tab === document.activeElement);
    if (index < 0) return;
    let next = null;
    if (e.key === 'ArrowRight') next = (index + 1) % TAB_LIST.length;
    else if (e.key === 'ArrowLeft') next = (index - 1 + TAB_LIST.length) % TAB_LIST.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = TAB_LIST.length - 1;
    if (next == null) return;
    e.preventDefault();
    selectTab(TAB_LIST[next].id, { focusTab: true });
  });
}
if (ui.interviewEnabled) {
  ui.interviewEnabled.addEventListener('change', () => setInterview(ui.interviewEnabled.checked));
}
if (ui.interviewLang) {
  ui.interviewLang.addEventListener('change', () => {
    answerLang = ui.interviewLang.value === 'en' ? 'en' : 'es';
    answerLangLoaded = true;
    updateHelpLang();
    sendConfig();
  });
}
if (ui.interviewSave) ui.interviewSave.addEventListener('click', saveInterviewProfile);
if (ui.interviewProfile) ui.interviewProfile.addEventListener('input', () => { profileDraft = true; });
if (ui.interviewCv && ui.interviewCvFile) {
  ui.interviewCv.addEventListener('click', () => ui.interviewCvFile.click());
  ui.interviewCvFile.addEventListener('change', () => {
    const [file] = ui.interviewCvFile.files;
    ui.interviewCvFile.value = ''; // picking the same file again must fire change
    if (file) readCv(file);
  });
}
if (ui.interviewModel) {
  ui.interviewModel.addEventListener('change', () => applyAssistModel(ui.interviewModel.value));
}

// ---------------------------------------------------------------- accounts («Cuentas», S3)
// Sign-in happens inside the engine home the daemon reads, so the dot only
// relays: it lists the engine's providers and starts a login there. Prompts,
// auth URLs and device codes arrive as auth_event; an answer goes back once and
// is never kept in the page. Inside Electron window.open is denied, so there the
// URL is shown with a copy button instead of a link.
let authState = { providers: null, mode: null, home: null, error: null };
let authFlow = null; // { providerId, node, prompt, done }

const TAB_LIST = [
  { id: 'model', tab: ui.tabModel, pane: ui.paneModel },
  { id: 'accounts', tab: ui.tabAccounts, pane: ui.paneAccounts },
  { id: 'interview', tab: ui.tabInterview, pane: ui.paneInterview },
].filter((entry) => entry.tab && entry.pane);

function selectTab(which, { focusTab = false } = {}) {
  const active = TAB_LIST.find((entry) => entry.id === which) ?? TAB_LIST[0];
  if (!active) return;
  for (const entry of TAB_LIST) {
    const selected = entry === active;
    entry.tab.setAttribute('aria-selected', String(selected));
    entry.tab.tabIndex = selected ? 0 : -1;
    entry.pane.hidden = !selected;
  }
  if (active.id === 'accounts') {
    clearAccountsError();
    renderAccounts();
    requestProviders();
  }
  if (active.id === 'interview') clearInterviewError();
  if (focusTab) active.tab.focus();
}

function requestProviders() {
  if (authBlocked) return;
  if (ws?.readyState === WebSocket.OPEN) {
    send({ type: 'auth_list' });
    return;
  }
  // No socket yet (or reconnecting): say so instead of waiting forever.
  authState = { providers: [], mode: authState.mode, home: authState.home, error: 'sin conexión con el daemon' };
  renderAccounts();
}

function showAccountsError(message) {
  if (!ui.accountsError) return;
  ui.accountsError.textContent = message;
  ui.accountsError.hidden = false;
}

function clearAccountsError() {
  if (!ui.accountsError) return;
  ui.accountsError.textContent = '';
  ui.accountsError.hidden = true;
}

function copyValue(text, done) {
  const finish = () => say(done);
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(text).then(finish, () => showAccountsError('No pude copiar al portapapeles.'));
    return;
  }
  showAccountsError('Este navegador no permite copiar desde la página.');
}

// A sign-in URL is engine input: only http(s) may become a real link. Anything
// else (javascript:, data:, file:, a relative path, a non-string) is inert text.
const SAFE_URL_SCHEMES = new Set(['https:', 'http:']);

function safeAccountUrl(url) {
  if (typeof url !== 'string') return '';
  const trimmed = url.trim();
  if (!trimmed) return '';
  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch {
    return '';
  }
  return SAFE_URL_SCHEMES.has(parsed.protocol) ? trimmed : '';
}

function accountLink(url) {
  // Only web links are links (L7: accountLink accepted any URL scheme):
  // javascript:, data:, file: or garbage are shown as inert text, never as
  // something the dot can be tricked into opening.
  const safe = safeAccountUrl(url);
  if (!safe) {
    const plain = document.createElement('p');
    plain.className = 'account-url';
    plain.textContent = typeof url === 'string' ? url : '';
    return plain;
  }
  // Electron denies window.open for any origin, so a plain <a> there is dead.
  if (IS_SHELL) {
    const wrap = document.createElement('p');
    wrap.className = 'account-url';
    const code = document.createElement('code');
    code.textContent = safe;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn ghost';
    button.textContent = 'Copiar enlace';
    button.addEventListener('click', () => copyValue(safe, 'Enlace copiado: pegalo en tu navegador.'));
    wrap.append(code, button);
    return wrap;
  }
  const link = document.createElement('a');
  link.href = safe;
  link.target = '_blank';
  link.rel = 'noreferrer';
  link.textContent = safe;
  return link;
}

function createFlowNode() {
  const node = document.createElement('div');
  node.className = 'account-flow';
  return node;
}

function flowLine(text, className = 'hint') {
  const flow = ensureFlow();
  const line = document.createElement('p');
  line.className = className;
  line.textContent = text;
  flow.node.append(line);
  flow.node.scrollTop = flow.node.scrollHeight;
  return line;
}

function ensureFlow() {
  if (!authFlow) {
    authFlow = { providerId: null, node: createFlowNode(), prompt: null, done: false };
    ui.accountsList.prepend(authFlow.node);
  }
  return authFlow;
}

function clearFlow() {
  authFlow?.node.remove();
  authFlow = null;
}

function renderAccounts() {
  if (!ui.accountsList) return;
  ui.accountsList.replaceChildren();
  const { providers, error } = authState;
  // In host mode these are the user's own Gentle Shell accounts (S3).
  ui.accountsNote.hidden = authState.mode !== 'host';
  if (authState.mode === 'host') {
    ui.accountsNote.textContent =
      'Estas son las cuentas de tu Gentle Shell' +
      (authState.home ? ` (${authState.home})` : '') +
      ': lo que cambies acá también cambia en tu terminal. Para tener cuentas propias del dot, arrancalo con GS_DOT_ENGINE_HOME.';
  }
  if (authFlow && authFlow.providerId === null) ui.accountsList.append(authFlow.node);
  if (error) {
    const failed = document.createElement('p');
    failed.className = 'settings-error';
    failed.textContent = `No pude leer las cuentas del motor: ${error}`;
    ui.accountsList.append(failed);
  }
  if (!providers) {
    const loading = document.createElement('p');
    loading.className = 'hint';
    loading.textContent = 'Leyendo las cuentas del motor…';
    ui.accountsList.append(loading);
    return;
  }
  if (!providers.length && !error) {
    const empty = document.createElement('p');
    empty.className = 'hint';
    empty.textContent = 'El motor no ofrece ninguna cuenta para iniciar sesión acá.';
    ui.accountsList.append(empty);
    return;
  }
  for (const provider of providers) ui.accountsList.append(accountCard(provider));
  // A flow whose provider vanished keeps its place at the top instead of disappearing.
  if (authFlow && !authFlow.node.isConnected) ui.accountsList.prepend(authFlow.node);
}

function accountButton(label, onClick, disabled = false) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn ghost';
  button.textContent = label;
  button.disabled = disabled;
  button.addEventListener('click', onClick);
  return button;
}

function accountCard(provider) {
  const card = document.createElement('article');
  card.className = 'account';
  card.dataset.provider = provider.id;
  const busy = Boolean(authFlow && !authFlow.done);

  const head = document.createElement('div');
  head.className = 'account-head';
  const name = document.createElement('strong');
  name.textContent = provider.name || provider.id;
  const badge = document.createElement('span');
  badge.className = 'state';
  badge.dataset.connected = String(Boolean(provider.connected));
  badge.textContent = provider.connected ? 'conectado' : 'sin sesión';
  head.append(name, badge);
  card.append(head);

  const id = document.createElement('code');
  id.className = 'provider-id';
  id.textContent = provider.source ? `${provider.id} · ${provider.source}` : provider.id;
  card.append(id);

  const methods = Array.isArray(provider.methods) ? provider.methods : [];
  const actions = document.createElement('div');
  actions.className = 'account-actions';
  if (methods.includes('oauth')) {
    actions.append(accountButton('Iniciar sesión', () => startLogin(provider.id, 'oauth'), busy));
  }
  if (methods.includes('api_key')) {
    actions.append(accountButton('API key', () => startLogin(provider.id, 'api_key'), busy));
  }
  if (provider.connected) {
    actions.append(accountButton('Cerrar sesión', () => logoutAccount(provider.id), busy));
  }
  if (actions.childElementCount) card.append(actions);

  const refused = provider.unsupported?.oauth;
  if (refused) {
    const hint = document.createElement('p');
    hint.className = 'hint';
    hint.textContent = refused;
    card.append(hint);
  }
  if (authFlow && authFlow.providerId === provider.id) card.append(authFlow.node);
  return card;
}

function startLogin(providerId, method) {
  clearAccountsError();
  clearFlow();
  authFlow = { providerId, node: createFlowNode(), prompt: null, done: false };
  renderAccounts();
  flowLine(method === 'oauth' ? 'Iniciando sesión…' : 'Guardando la API key…', 'hint');
  // Visible while the sign-in runs, so a stuck flow is never a dead end (R4-004).
  authFlow.node.append(accountCancelButton());
  send({ type: 'auth_login', providerId, method });
}

function accountCancelButton() {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn ghost account-cancel';
  button.textContent = 'Cancelar';
  button.addEventListener('click', () => {
    if (!authFlow || authFlow.done) return;
    send({ type: 'auth_cancel' });
    button.disabled = true;
    button.textContent = 'Cancelando…';
  });
  return button;
}

function logoutAccount(providerId) {
  clearAccountsError();
  clearFlow();
  say(`Cerrando la sesión de ${providerId}…`);
  send({ type: 'auth_logout', providerId });
}

function onAuthProviders(msg) {
  authState = {
    providers: Array.isArray(msg.providers) ? msg.providers : [],
    mode: msg.mode ?? null,
    home: msg.home ?? null,
    error: msg.error ?? null,
  };
  renderAccounts(); // keeps a running flow attached to its provider card
}

function onAuthEvent(msg) {
  const flow = ensureFlow();
  switch (msg.kind) {
    case 'auth_url': {
      flowLine('Abrí este enlace para autorizar:');
      flow.node.append(accountLink(msg.url));
      if (msg.instructions) flowLine(msg.instructions);
      break;
    }
    case 'device_code': {
      const line = document.createElement('p');
      line.className = 'account-device';
      const code = document.createElement('code');
      code.textContent = msg.code;
      line.append('Código: ', code);
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn ghost';
      button.textContent = 'Copiar código';
      button.addEventListener('click', () => copyValue(msg.code, 'Código copiado.'));
      line.append(button);
      flow.node.append(line);
      if (msg.url) {
        flowLine('Después entrá en:');
        flow.node.append(accountLink(msg.url));
      }
      break;
    }
    case 'prompt':
      flow.prompt = msg;
      flow.node.append(promptForm(msg));
      break;
    case 'progress':
      flowLine(msg.message || '…');
      break;
    default:
      flowLine(msg.message || String(msg.kind));
  }
  renderAccountsKeepingFlow();
}

function renderAccountsKeepingFlow() {
  // Re-render only the headers/buttons: the flow node is appended again by
  // accountCard, so its children (and the focused input) survive.
  renderAccounts();
  const input = ui.accountsList.querySelector('.account-flow input, .account-flow select');
  if (input && !input.disabled) input.focus();
}

function promptForm(prompt) {
  const form = document.createElement('form');
  form.className = 'account-prompt';
  const label = document.createElement('label');
  label.textContent = prompt.message || 'Respuesta';
  const id = `auth-prompt-${prompt.id}`;
  label.htmlFor = id;
  form.append(label);

  let control;
  if (Array.isArray(prompt.options) && prompt.options.length) {
    control = document.createElement('select');
    for (const option of prompt.options) {
      const item = document.createElement('option');
      item.value = option.id;
      item.textContent = option.label || option.id;
      control.append(item);
    }
  } else {
    control = document.createElement('input');
    control.type = prompt.secret || prompt.input === 'password' ? 'password' : 'text';
    control.autocomplete = prompt.secret ? 'off' : 'one-time-code';
    control.spellcheck = false;
  }
  control.id = id;
  control.name = 'answer';
  const send = document.createElement('button');
  send.type = 'submit';
  send.className = 'btn';
  send.textContent = 'Enviar';
  form.append(control, send);

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const value = control.value ?? '';
    if (!value.trim()) return;
    // The answer leaves the page once and is not kept anywhere.
    if (ws?.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'auth_answer', id: prompt.id, value }));
    }
    control.value = '';
    control.disabled = true;
    send.disabled = true;
    // `authFlow`, not a local `flow`: this handler used to throw a ReferenceError
    // after sending, so the form never settled (L7).
    if (authFlow) authFlow.prompt = null;
  });
  return form;
}

function onAuthDone(msg) {
  const flow = authFlow;
  if (flow) {
    flow.done = true;
    const cancel = flow.node.querySelector('.account-cancel');
    if (cancel) cancel.disabled = true;
    if (msg.ok) clearFlow();
  }
  if (msg.ok) {
    say('Cuenta actualizada. El motor se reinicia con las credenciales nuevas.');
    clearAccountsError();
    // The daemon already restarted the engine; read the model list again (S3).
    refreshModels();
    refreshStatus();
    requestProviders();
    return;
  }
  const message = msg.error || 'No se pudo completar la operación.';
  if (flow) flowLine(message, 'settings-error');
  showAccountsError(message);
  requestProviders();
}

// ---------------------------------------------------------------- interview («Entrevista», S6)
function updateHelpLang() {
  if (ui.helpTag) ui.helpTag.textContent = answerLang;
}

function applyInterviewSettings(data) {
  if (!ui.interviewProfile || !ui.interviewLang) return;
  if (readingCv || profileDraft) { /* keep the unsaved text */ }
  else if (typeof data.profile === 'string') ui.interviewProfile.value = data.profile;
  else if (data.profile == null) ui.interviewProfile.value = '';
  const savedLang = data.answerLang === 'en' ? 'en' : data.answerLang === 'es' ? 'es' : null;
  if (!savedLang) return;
  ui.interviewLang.value = savedLang;
  answerLangLoaded = true;
  if (savedLang !== answerLang) {
    answerLang = savedLang;
    updateHelpLang();
  }
  sendConfig();
}

function clearInterviewError() {
  if (!ui.interviewError) return;
  ui.interviewError.textContent = '';
  ui.interviewError.hidden = true;
}

function showInterviewError(message) {
  if (!ui.interviewError) return;
  ui.interviewError.textContent = message;
  ui.interviewError.hidden = false;
}

async function applyAssistModel(value) {
  if (authBlocked) return;
  clearInterviewError();
  if (ui.interviewModel) ui.interviewModel.disabled = true;
  try {
    const res = await apiFetch('api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ assistModel: value || null }),
    });
    if (res.status === 401) { authFailed(); throw new Error('clave de acceso requerida'); }
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.error || body.detail || body.message || `HTTP ${res.status}`);
    assistModel = body.assistModel ?? null;
    renderAssistModels();
    if (assistModel) say('Modelo de la ayuda actualizado.');
    else say('La ayuda usa el mismo modelo que la traducción.');
  } catch (err) {
    showInterviewError(err.message);
    renderAssistModels(); // back to what is actually saved
  } finally {
    if (ui.interviewModel) ui.interviewModel.disabled = false;
  }
}

let readingCv = false;
let profileDraft = false; // unsaved text: reopening the settings must not overwrite it

// The text lands in the textarea only: the user reviews it and saves it.
async function readCv(file) {
  if (authBlocked || readingCv) return;
  clearInterviewError();
  readingCv = true;
  const controls = [ui.interviewCv, ui.interviewSave, ui.interviewProfile];
  for (const control of controls) control.disabled = true;
  ui.interviewCvStatus.textContent = `Leyendo ${file.name}… puede tardar un minuto.`;
  try {
    const res = await apiFetch('api/profile/pdf', {
      method: 'POST',
      headers: { 'Content-Type': 'application/pdf' },
      body: file,
    });
    if (res.status === 401) { authFailed(); throw new Error('clave de acceso requerida'); }
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.error || body.detail || `HTTP ${res.status}`);
    ui.interviewProfile.value = body.profile;
    profileDraft = true;
    ui.interviewCvStatus.textContent = 'Listo. Revisá el texto y tocá «Guardar perfil».';
  } catch (err) {
    ui.interviewCvStatus.textContent = 'No se cambió tu perfil.';
    showInterviewError(err.message);
  } finally {
    readingCv = false;
    for (const control of controls) control.disabled = false;
  }
}

async function saveInterviewProfile() {
  if (authBlocked) return;
  clearInterviewError();
  const profile = ui.interviewProfile.value;
  const lang = ui.interviewLang.value === 'en' ? 'en' : 'es';
  ui.interviewSave.disabled = true;
  try {
    const res = await apiFetch('api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ profile, answerLang: lang }),
    });
    if (res.status === 401) { authFailed(); throw new Error('clave de acceso requerida'); }
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.error || body.detail || body.message || `HTTP ${res.status}`);
    profileDraft = false;
    if (typeof body.profile === 'string') ui.interviewProfile.value = body.profile;
    if (body.answerLang === 'es' || body.answerLang === 'en') ui.interviewLang.value = body.answerLang;
    answerLang = ui.interviewLang.value === 'en' ? 'en' : 'es';
    answerLangLoaded = true;
    updateHelpLang();
    sendConfig();
    if (ui.interviewCvStatus) ui.interviewCvStatus.textContent = 'Perfil guardado.';
    say('Perfil de entrevista guardado.');
  } catch (err) {
    showInterviewError(err.message);
  } finally {
    ui.interviewSave.disabled = false;
  }
}

function syncAskButton(row, id) {
  if (!row?.src) return;
  const existing = row.src.querySelector('.assist-ask');
  const wanted = interview && Boolean(row.committed);
  if (wanted && !existing) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'assist-ask';
    button.textContent = 'Responder esto';
    button.title = 'Pedir ayuda para esta línea';
    button.addEventListener('click', () => send({ type: 'assist', id }));
    row.src.append(button);
    row.src.classList.add('has-ask');
  } else if (!wanted) {
    if (existing) existing.remove();
    row.src.classList.remove('has-ask');
  }
}

function setInterview(on) {
  interview = Boolean(on);
  if (ui.interviewEnabled) ui.interviewEnabled.checked = interview;
  if (ui.columns) ui.columns.classList.toggle('interview', interview);
  if (ui.helpSection) ui.helpSection.hidden = !interview;
  for (const [id, row] of rows) syncAskButton(row, id);
  sendConfig();
}

function resetInterviewSession() {
  helpRows.clear();
  if (ui.linesHelp) ui.linesHelp.replaceChildren();
  if (ui.linesSrc) {
    for (const button of ui.linesSrc.querySelectorAll('.assist-ask')) button.remove();
    for (const row of ui.linesSrc.querySelectorAll('li.has-ask')) row.classList.remove('has-ask');
  }
}

function ensureHelpRow(id) {
  let entry = helpRows.get(id);
  if (entry) return entry;
  const node = document.createElement('li');
  node.className = 'help-item';
  node.dataset.id = id;
  if (ui.linesHelp) ui.linesHelp.append(node);
  entry = { node, state: 'pending', data: null };
  helpRows.set(id, entry);
  return entry;
}

function showHelpPending(id) {
  if (!rows.has(id) || !ui.linesHelp) return;
  const entry = ensureHelpRow(id);
  entry.state = 'pending';
  entry.data = null;
  entry.node.className = 'help-item pending';
  entry.node.replaceChildren();
  const pending = document.createElement('p');
  pending.className = 'help-pending';
  pending.textContent = 'Buscando ayuda…';
  entry.node.append(pending);
  follow();
}

function showHelp(msg) {
  const { id } = msg;
  if (!rows.has(id) || !ui.linesHelp) return;
  const entry = ensureHelpRow(id);
  const points = Array.isArray(msg.points)
    ? msg.points.filter((point) => typeof point === 'string' && point.trim())
    : [];
  const question = typeof msg.question === 'string' ? msg.question : '';
  const answer = typeof msg.answer === 'string' ? msg.answer : '';
  const node = entry.node;
  node.className = 'help-item ready';
  node.replaceChildren();
  const heading = document.createElement('p');
  heading.className = 'help-question';
  heading.textContent = question;
  node.append(heading);
  if (points.length) {
    const list = document.createElement('ul');
    list.className = 'help-points';
    for (const point of points) {
      const item = document.createElement('li');
      item.textContent = point;
      list.append(item);
    }
    node.append(list);
  }
  const details = document.createElement('details');
  details.className = 'help-details';
  const summary = document.createElement('summary');
  summary.textContent = 'Ver respuesta completa';
  const body = document.createElement('p');
  body.className = 'help-answer';
  body.textContent = answer;
  details.append(summary, body);
  node.append(details);
  entry.state = 'ready';
  entry.data = { question, points, answer, lang: msg.lang || '', forced: Boolean(msg.forced) };
  follow();
}

function skipHelp(id) {
  const entry = helpRows.get(id);
  if (!entry) return;
  entry.node.remove();
  helpRows.delete(id);
}

function markHelpError(msg) {
  const { id } = msg;
  if (!rows.has(id) || !ui.linesHelp) return;
  const entry = ensureHelpRow(id);
  const message = msg.message || 'No se pudo obtener la ayuda.';
  entry.state = 'error';
  entry.data = null;
  entry.node.className = 'help-item failed';
  entry.node.replaceChildren();
  const line = document.createElement('p');
  line.className = 'help-error';
  line.textContent = message;
  entry.node.append(line);
  follow();
}

// ---------------------------------------------------------------- captions
// A line lives in the DOM while it is being spoken ("partial": the stable
// prefix in normal type plus the volatile tail dimmed) and turns into a
// "provisional" row (first-pass text, dimmed) when the server closes it at
// punctuation or a pause, then into the committed "segment" row: the final
// pass replaces the provisional text in place (same id).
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

function addSegment({ id, text, lang }, { provisional = false } = {}) {
  ui.empty.hidden = true;
  if (partialRow && partialRow.id === id) clearPartial();
  const existing = rows.get(id);
  if (existing && existing.src.classList.contains('provisional')) {
    // The final text of a line already shown provisionally: replace it in place.
    existing.src.querySelector('.lang').textContent = langLabel(lang);
    existing.src.querySelector('.text').textContent = text;
    existing.src.classList.toggle('provisional', provisional);
    if (!provisional) existing.committed = true;
    syncAskButton(existing, id);
    follow();
    return;
  }
  const src = document.createElement('li');
  src.dataset.id = id;
  src.innerHTML = '<span class="lang"></span><span class="text"></span>';
  src.querySelector('.lang').textContent = langLabel(lang);
  src.querySelector('.text').textContent = text;
  if (provisional) src.classList.add('provisional');

  const dst = document.createElement('li');
  dst.dataset.id = id;
  dst.className = 'pending';
  dst.innerHTML = '<span class="lang"></span><span class="text"></span>';
  dst.querySelector('.lang').textContent = langLabel(ui.targetLang.value);

  const row = { src, dst, committed: !provisional };
  rows.set(id, row);
  ui.linesSrc.append(src);
  ui.linesDst.append(dst);
  syncAskButton(row, id);
  follow();
}

// Translations arrive keyed by the line ids they cover: one id normally, or
// several when bursty speech made the server coalesce waiting lines into a
// single request. Only the last id carries the text; the others are marked as
// folded into it so the columns stay aligned.
function groupIds(msg) {
  return Array.isArray(msg.ids) && msg.ids.length ? msg.ids : [msg.id];
}

// Lines translated together share ONE translation row (the last id's): the
// other rows of the group leave the translation column instead of leaving gaps.
function foldGroup(ids) {
  for (const id of ids.slice(0, -1)) {
    const merged = rows.get(id);
    if (!merged || merged.folded) continue;
    merged.dst.remove();
    merged.folded = true;
  }
}

function appendTranslation(msg) {
  const ids = groupIds(msg);
  foldGroup(ids);
  const row = rows.get(ids[ids.length - 1]);
  if (!row) return;
  row.dst.classList.remove('pending');
  row.dst.querySelector('.text').textContent += msg.delta;
  follow();
}

function setTranslation(msg) {
  const ids = groupIds(msg);
  const last = ids[ids.length - 1];
  foldGroup(ids);
  const row = rows.get(last);
  if (!row) return;
  row.dst.className = msg.skipped ? 'same' : '';
  row.dst.querySelector('.text').textContent = msg.text;
  follow();
}

function markTranslationError(msg) {
  const ids = groupIds(msg);
  foldGroup(ids);
  for (const id of ids.slice(-1)) {
    const row = rows.get(id);
    if (!row) continue;
    row.dst.className = 'failed';
    row.dst.querySelector('.text').textContent = `(sin traducción: ${msg.message})`;
  }
}

// Keep the newest line visible unless the reader scrolled up to re-read.
function follow() {
  for (const list of [ui.linesSrc, ui.linesDst, ui.linesHelp]) {
    if (!list) continue;
    if (list.dataset.follow !== 'off') list.scrollTop = list.scrollHeight;
  }
}
for (const list of [ui.linesSrc, ui.linesDst, ui.linesHelp]) {
  if (!list) continue;
  list.addEventListener('scroll', () => {
    list.dataset.follow = list.scrollHeight - list.scrollTop - list.clientHeight < 80 ? 'on' : 'off';
  });
}

function helpText(entry) {
  if (!entry || entry.state !== 'ready' || !entry.data) return '';
  const { question, points, answer } = entry.data;
  const parts = [];
  if (question) parts.push(`Ayuda: ${question}`);
  for (const point of points) parts.push(`• ${point}`);
  if (answer) parts.push(`Respuesta: ${answer}`);
  return parts.length ? `\n${parts.join('\n')}` : '';
}

function transcriptText() {
  const lines = [];
  for (const [id, { src, dst, folded }] of rows) {
    const base = folded
      ? src.querySelector('.text').textContent
      : `${src.querySelector('.text').textContent}\n→ ${dst.querySelector('.text').textContent}`;
    const help = interview ? helpText(helpRows.get(id)) : '';
    lines.push(base + help);
  }
  if (partialRow) {
    const spoken = partialRow.src.querySelector('.text').textContent;
    if (spoken.trim()) lines.push(`${spoken}\n→ …`);
  }
  return lines.join('\n\n');
}

// ---------------------------------------------------------------- picture-in-picture
// Document PiP (Chromium) floats the captions above every window, so you can
// read them on top of the meeting or video you are listening to. The desktop
// shell already is a floating window, so it does not need this.
let pipWindow = null;

async function togglePip() {
  if (IS_SHELL) return;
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

// ---------------------------------------------------------------- desktop shell
// `?shell=desktop`: the window itself is the panel. Move the panel out of the
// popover, hide everything that belongs to the browser page, and offer the
// shell's own affordances (hide panel, draggable header).
function setupShell() {
  if (IS_SHELL) {
    document.body.classList.add('shell');
    document.body.append(ui.panel);
    ui.captions.hidden = true;
    ui.close.hidden = true;
    ui.pip.hidden = true;
    ui.hide.hidden = !window.gsDot?.hide;
  } else if ('documentPictureInPicture' in window) {
    ui.pip.hidden = false;
  }
}

// ---------------------------------------------------------------- wiring
ui.play.addEventListener('click', doPlay);
ui.pause.addEventListener('click', doPause);
ui.stop.addEventListener('click', doStop);
ui.miniToggle.addEventListener('click', () => (state === 'listening' ? doPause() : doPlay()));
ui.miniStop.addEventListener('click', doStop);
ui.pip.addEventListener('click', togglePip);
ui.hide.addEventListener('click', () => window.gsDot?.hide());
ui.copy.addEventListener('click', async () => {
  await navigator.clipboard.writeText(transcriptText());
  say('Copiado al portapapeles.');
});
ui.clear.addEventListener('click', () => {
  rows.clear();
  partialRow = null;
  helpRows.clear();
  ui.linesSrc.replaceChildren();
  ui.linesDst.replaceChildren();
  if (ui.linesHelp) ui.linesHelp.replaceChildren();
  ui.empty.hidden = false;
});

// Keyboard (outside form controls): Space = play/pause, S = stop, Esc = close settings.
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && !ui.settings.hidden) { closeSettings(); return; }
  if (e.target.closest('input, select, textarea, button')) return;
  if (e.code === 'Space') { e.preventDefault(); state === 'listening' ? doPause() : doPlay(); }
  if (e.key === 's') doStop();
});

setupShell();
setSource(sourceKind, { persist: false });
syncLangs();
updateModelLabel();
updateHelpLang();
setState('idle');
updateTransport();
if (authBlocked && IS_SHELL && typeof window.gsDot?.requestKey === 'function') {
  // Desktop panel without its key: the shell re-proves the daemon and reloads us with it.
  say('Recuperando la clave de acceso…');
  window.gsDot.requestKey();
  setTimeout(() => authFailed('Falta la clave de acceso.', authMissingMessage()), 4000);
} else if (authBlocked) {
  authFailed('Falta la clave de acceso.', authMissingMessage());
} else {
  connect();
  refreshDevices({ unlock: IS_SHELL });
  refreshStatus();
}
