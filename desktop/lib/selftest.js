'use strict';

// Self-test used to prove the shell works end to end on this machine:
// `GS_DOT_SELFTEST=1 npm start`. It verifies /health, that the overlay really
// loaded the daemon page, that the global shortcut is registered, and it probes
// the audio devices available to the renderer (mic + getDisplayMedia + monitor
// sources). It writes /tmp/gs-dot-selftest.json plus a /tmp/gs-dot-selftest.png
// screenshot and quits.

const { app } = require('electron');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');

const { readToken, sameOrigin, verifyDaemon } = require('./auth');
const { isShown, revealWindow } = require('./window');

const REPORT_JSON = path.join(os.tmpdir(), 'gs-dot-selftest.json');
const REPORT_PNG = path.join(os.tmpdir(), 'gs-dot-selftest.png');
const PROBE_TIMEOUT_MS = 30_000;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const sanitizeUrl = (value) => String(value || '').replace(/#token=.*$/, '#token=…');

// Contract check for the preload bridge (desktop/README.md).
const PRELOAD_PROBE = `({
  platform: window.gsDot && window.gsDot.platform,
  hide: typeof (window.gsDot && window.gsDot.hide),
  quit: typeof (window.gsDot && window.gsDot.quit),
  shellParam: new URLSearchParams(location.search).get('shell'),
  nodeInRenderer: typeof require !== 'undefined' || typeof process !== 'undefined',
})`;

// Runs inside the renderer, on the daemon's origin, with a user gesture so
// getDisplayMedia does not need a real click.
const AUDIO_PROBE = `(async () => {
  const out = { audioInputs: [], audioOutputs: [] };

  const measure = async (stream, ms) => {
    const ctx = new AudioContext();
    const source = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 2048;
    source.connect(analyser);
    const buffer = new Float32Array(analyser.fftSize);
    let sum = 0;
    let peak = 0;
    let samples = 0;
    const end = performance.now() + ms;
    while (performance.now() < end) {
      await new Promise((resolve) => setTimeout(resolve, 100));
      analyser.getFloatTimeDomainData(buffer);
      for (const value of buffer) {
        sum += value * value;
        peak = Math.max(peak, Math.abs(value));
        samples += 1;
      }
    }
    await ctx.close();
    return { rms: Math.sqrt(sum / Math.max(samples, 1)), peak, sampleRate: ctx.sampleRate };
  };

  try {
    const devices = await navigator.mediaDevices.enumerateDevices();
    out.audioInputs = devices
      .filter((d) => d.kind === 'audioinput')
      .map((d) => ({ deviceId: d.deviceId, label: d.label, groupId: d.groupId }));
    out.audioOutputs = devices
      .filter((d) => d.kind === 'audiooutput')
      .map((d) => ({ deviceId: d.deviceId, label: d.label, groupId: d.groupId }));
  } catch (err) {
    out.enumerateError = String(err);
  }

  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    out.mic = {
      audioTracks: stream.getAudioTracks().length,
      labels: stream.getAudioTracks().map((t) => t.label),
      settings: stream.getAudioTracks().map((t) => t.getSettings()),
    };
    stream.getTracks().forEach((t) => t.stop());
  } catch (err) {
    out.micError = String(err);
  }

  try {
    const stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true });
    out.displayMedia = {
      videoTracks: stream.getVideoTracks().length,
      audioTracks: stream.getAudioTracks().length,
      audioLabels: stream.getAudioTracks().map((t) => t.label),
    };
    stream.getTracks().forEach((t) => t.stop());
  } catch (err) {
    out.displayMediaError = String(err);
  }

  // The camera must never be granted, not even to the daemon page (S2, R1-002).
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ video: true });
    out.camera = { granted: true, videoTracks: stream.getVideoTracks().length };
    stream.getTracks().forEach((t) => t.stop());
  } catch (err) {
    out.camera = { granted: false, error: String(err) };
  }

  // The shell's PipeWire virtual source (see desktop/README.md).
  const systemDevice = (out.audioInputs || []).find((d) => /gs dot|monitor of|monitor/i.test(d.label || ''));
  out.systemSourceDevice = systemDevice || null;
  if (systemDevice) {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { deviceId: { exact: systemDevice.deviceId } },
      });
      out.systemCapture = {
        audioTracks: stream.getAudioTracks().length,
        labels: stream.getAudioTracks().map((t) => t.label),
        signal: await measure(stream, 900),
      };
      stream.getTracks().forEach((t) => t.stop());
    } catch (err) {
      out.systemCaptureError = String(err);
    }
  }
  return out;
})()`;

function withTimeout(promise, ms, label) {
  return Promise.race([
    promise,
    new Promise((_, reject) => setTimeout(() => reject(new Error(`${label}: timeout tras ${ms} ms`)), ms)),
  ]);
}

/** The overlay may not leave the daemon origin, and may not open windows. */
async function probeNavigation(win, baseUrl) {
  const before = sanitizeUrl(win.webContents.getURL());
  await win.webContents.executeJavaScript("location.assign('https://example.invalid/')", true).catch(() => {});
  await sleep(700);
  const after = win.webContents.getURL();
  const windowOpenDenied = await win.webContents
    .executeJavaScript("window.open('https://example.invalid/') === null", true)
    .catch(() => null);
  return {
    before,
    after: sanitizeUrl(after),
    blocked: sameOrigin(after, baseUrl),
    windowOpenDenied: windowOpenDenied === true,
  };
}

/** A plain HTTP server squatting the port must not pass the key proof. */
async function probeImpostor(token) {
  const server = http.createServer((req, res) => {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    if (req.url === '/health') res.end(JSON.stringify({ ok: true }));
    else res.end(JSON.stringify({ algorithm: 'hmac-sha256', proof: '0'.repeat(64) }));
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const url = `http://127.0.0.1:${server.address().port}`;
  try {
    const proof = await verifyDaemon({ baseUrl: url, token });
    return { url, healthWouldAnswer: true, ok: proof.ok, reason: proof.reason };
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
}

/** Cost of the key proof, so "grants re-verify" stays cheap enough. */
async function timeVerification(daemon, token, runs = 20) {
  const samples = [];
  for (let index = 0; index < runs; index += 1) {
    const proof = await daemon.verifyKey(token);
    if (!proof.ok) return { ok: false, reason: proof.reason, samples };
    samples.push(proof.ms);
  }
  const sorted = [...samples].sort((a, b) => a - b);
  return {
    ok: true,
    runs,
    minMs: sorted[0],
    medianMs: sorted[Math.floor(sorted.length / 2)],
    maxMs: sorted[sorted.length - 1],
    meanMs: samples.reduce((sum, value) => sum + value, 0) / samples.length,
  };
}

/**
 * @param {{ win: Electron.BrowserWindow, daemon: import('./daemon').Daemon,
 *           accelerator: string, shortcutRegistered: boolean,
 *           displayAudioMode: string }} options
 */
async function runSelfTest({
  win,
  daemon,
  systemAudio,
  accelerator,
  shortcutRegistered,
  displayAudioMode,
  trayReady,
  tokenFile,
}) {
  const report = {
    startedAt: new Date().toISOString(),
    ok: false,
    versions: {
      electron: process.versions.electron,
      chromium: process.versions.chrome,
      node: process.versions.node,
    },
    platform: {
      platform: process.platform,
      arch: process.arch,
      sessionType: process.env.XDG_SESSION_TYPE || null,
      display: process.env.DISPLAY || null,
      waylandDisplay: process.env.WAYLAND_DISPLAY || null,
    },
    daemon: { mode: daemon.mode, baseUrl: daemon.baseUrl, logFile: daemon.logFile, health: null },
    auth: { tokenFile: tokenFile || null, verified: null, localDefence: null, verifyCost: null, impostor: null },
    navigation: null,
    window: { url: null, screenshot: null, visible: null, alwaysOnTop: null },
    shortcut: { accelerator, registered: Boolean(shortcutRegistered) },
    displayAudioMode,
    systemAudio: systemAudio ? systemAudio.describe() : null,
    trayReady: Boolean(trayReady),
    preload: null,
    audio: null,
  };

  try {
    // 1. the daemon answers
    const res = await fetch(`${daemon.baseUrl}/health`, { signal: AbortSignal.timeout(3_000) });
    report.daemon.health = { status: res.status, body: await res.json().catch(() => null) };

    // 2. the overlay loaded the daemon page
    report.window.url = sanitizeUrl(win.webContents.getURL());
    report.window.visible = win.isVisible();
    report.window.alwaysOnTop = win.isAlwaysOnTop();

    // The window must be visible to produce a meaningful screenshot.
    if (!win.isVisible()) win.show();
    await new Promise((resolve) => setTimeout(resolve, 1_200));
    const image = await win.webContents.capturePage();
    fs.writeFileSync(REPORT_PNG, image.toPNG());
    report.window.screenshot = REPORT_PNG;
    report.window.screenshotEmpty = image.isEmpty();

    // 3. the global shortcut is registered (checked by the caller)
    // 4. the preload bridge is reachable and hide() crosses IPC: the panel's
    //    ⌄ minimizes it to the dock (it shows in the taskbar while minimized)
    report.preload = await win.webContents.executeJavaScript(PRELOAD_PROBE, true);
    await win.webContents.executeJavaScript('window.gsDot && window.gsDot.hide()', true);
    await sleep(500);
    report.preload.hiddenViaIpc = !isShown(win);
    report.preload.minimizedToDock = win.isMinimized();
    if (report.preload.hiddenViaIpc) {
      revealWindow(win);
      await sleep(300);
    }

    // 5. audio devices as the renderer sees them
    report.audio = await withTimeout(
      win.webContents.executeJavaScript(AUDIO_PROBE, true),
      PROBE_TIMEOUT_MS,
      'audio probe',
    );

    // 6. position/size are persisted to window-state.json and restored on start
    const before = win.getBounds();
    win.setBounds({ ...before, x: before.x + 40, y: before.y + 40 });
    await sleep(900);
    const stateFile = path.join(app.getPath('userData'), 'window-state.json');
    let saved = null;
    try {
      saved = JSON.parse(fs.readFileSync(stateFile, 'utf8'));
    } catch {
      saved = null;
    }
    report.windowState = {
      file: stateFile,
      saved,
      persistedMovedBounds: Boolean(saved && saved.x === before.x + 40 && saved.y === before.y + 40),
    };
    win.setBounds(before);
    await sleep(600);

    // 7. the key proof: the real daemon passes, an impostor on another port does not
    const token = readToken(tokenFile);
    const proof = await daemon.verifyKey(token);
    report.auth.verified = { ok: proof.ok, reason: proof.reason, ms: proof.ms };
    report.auth.localDefence = proof.local;
    report.auth.impostor = await probeImpostor(token);
    report.auth.verifyCost = await timeVerification(daemon, token);

    // 8. the panel cannot navigate away nor open windows
    report.navigation = await probeNavigation(win, daemon.baseUrl);

    report.ok =
      Boolean(report.daemon.health && report.daemon.health.body && report.daemon.health.body.ok) &&
      report.shortcut.registered &&
      typeof report.window.url === 'string' &&
      report.window.url.includes('/?shell=desktop') &&
      !report.window.screenshotEmpty &&
      report.preload.hide === 'function' &&
      report.preload.quit === 'function' &&
      Boolean(report.preload.platform) &&
      report.preload.hiddenViaIpc === true &&
      report.windowState.persistedMovedBounds === true &&
      report.auth.verified.ok === true &&
      report.auth.impostor.ok === false &&
      report.auth.verifyCost.ok === true &&
      report.navigation.blocked === true &&
      report.navigation.windowOpenDenied === true &&
      Boolean(report.audio && report.audio.camera && report.audio.camera.granted === false);
    if (systemAudio) report.systemAudio = systemAudio.describe();
  } catch (err) {
    report.error = err && err.message ? err.message : String(err);
  }

  report.finishedAt = new Date().toISOString();
  fs.writeFileSync(REPORT_JSON, `${JSON.stringify(report, null, 2)}\n`);
  console.log(`[gs-dot] selftest ok=${report.ok} report=${REPORT_JSON} screenshot=${REPORT_PNG}`);
  return report;
}

module.exports = { runSelfTest, REPORT_JSON, REPORT_PNG };
