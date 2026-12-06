'use strict';

// GS Dot desktop shell.
//
// Opens the dot like Gentle Dot does: a floating, always-on-top panel over
// whatever you are doing, toggled by a global shortcut or the tray icon. The
// panel is the existing web UI served by the host daemon, loaded with
// `?shell=desktop` so the page knows it is inside the shell.
//
// The daemon (FastAPI on 127.0.0.1:4318) is either attached to, when it already
// answers /health, or spawned from the repo venv. Only a daemon we spawned is
// killed on quit.

const { app, BrowserWindow, Tray, Menu, globalShortcut, session, ipcMain, shell, dialog, screen, desktopCapturer } =
  require('electron');
const fs = require('node:fs');
const path = require('node:path');

const { Daemon } = require('./lib/daemon');
const { DEFAULT_SHORTCUT, loadSettings, loadWindowState, saveWindowState } = require('./lib/store');
const { createTrayIcon } = require('./lib/icon');
const { runSelfTest, REPORT_JSON, REPORT_PNG } = require('./lib/selftest');
const { SystemAudioBridge } = require('./lib/system-audio');

const REPO_ROOT = path.resolve(__dirname, '..');
const PORT = Number(process.env.GS_DOT_PORT || 4318);
const SELFTEST = process.env.GS_DOT_SELFTEST === '1';
const TRANSPARENT = process.env.GS_DOT_TRANSPARENT === '1';
// Chromium/Electron only implements system-audio loopback on Windows (checked
// against Electron 45 docs: Streams.audio 'loopback' is "currently only
// supported on Windows"). On Linux the shell provides a PipeWire virtual source
// instead; see lib/system-audio.js and README.md.
const LOOPBACK_AUDIO = process.platform === 'win32' || process.env.GS_DOT_LOOPBACK === '1';
const PANEL_URL_SUFFIX = '/?shell=desktop';

const log = (...args) => console.log('[gs-dot]', ...args);

let daemon = null;
let systemAudio = null;
let win = null;
let tray = null;
let settings = null;
let activeShortcut = null;
let quitting = false;
let saveBoundsTimer = null;

// ---------------------------------------------------------------- lifecycle

if (!app.requestSingleInstanceLock()) {
  // Another instance owns the tray and the shortcut; it will show the panel.
  app.quit();
} else {
  app.on('second-instance', () => showOverlay());
  app.whenReady().then(bootstrap).catch(fatal);
}

app.on('window-all-closed', () => {
  // Tray app: keep running with the panel hidden instead of quitting.
});

app.on('before-quit', (event) => {
  if (quitting) return;
  event.preventDefault();
  quitting = true;
  log(`cerrando (daemon ${daemon ? daemon.mode : 'sin daemon'})`);
  systemAudio?.stop();
  const force = setTimeout(() => {
    log('el daemon no terminó a tiempo; salgo igual');
    daemon?.killSync();
    app.exit(0);
  }, 8_000);
  const stop = daemon ? daemon.stop() : Promise.resolve();
  stop.catch(() => {}).finally(() => {
    clearTimeout(force);
    app.exit(0);
  });
});

app.on('will-quit', () => {
  globalShortcut.unregisterAll();
  systemAudio?.stop();
  daemon?.killSync();
});

// Signal fallback: Chromium's own SIGTERM/SIGINT handling runs `before-quit` on
// Electron 45, but keep a synchronous exit path in case a future build does not.
for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => {
    log(`señal ${signal}: cerrando`);
    systemAudio?.stop();
    daemon?.killSync();
    app.exit(0);
  });
}

async function bootstrap() {
  const userDataDir = app.getPath('userData');
  daemon = new Daemon({ repoRoot: REPO_ROOT, port: PORT, userDataDir });
  if (SELFTEST) log(`selftest activo; reporte en ${REPORT_JSON} y captura en ${REPORT_PNG}`);

  await daemon.start();
  log(`daemon ${daemon.mode === 'attached' ? 'ya estaba corriendo, me conecto' : 'arrancado por la app'}: ${daemon.baseUrl}`);
  if (daemon.mode === 'spawned') log(`log del daemon: ${daemon.logFile}`);

  settings = loadSettings(userDataDir);
  configureSession(daemon);

  // Give the renderer a system-audio input device before the page is loaded.
  systemAudio = new SystemAudioBridge({ log });
  await systemAudio.start();

  win = createOverlayWindow();
  createTray();
  const registered = registerShortcut(settings.shortcut);

  try {
    await loadOverlay();
    log(`panel cargado: ${win.webContents.getURL()}`);
  } catch (err) {
    if (SELFTEST) {
      await finishSelfTest(registered, err);
      return;
    }
    throw err;
  }

  if (SELFTEST) await finishSelfTest(registered);
}

async function finishSelfTest(registered, loadError) {
  const report = await runSelfTest({
    win,
    daemon,
    systemAudio,
    accelerator: activeShortcut || settings.shortcut,
    shortcutRegistered: Boolean(activeShortcut) && registered && globalShortcut.isRegistered(activeShortcut),
    displayAudioMode: LOOPBACK_AUDIO ? 'loopback' : 'loopback-unavailable-on-this-platform',
    trayReady: Boolean(tray),
  });
  if (loadError) log(`error de carga durante el selftest: ${loadError.message}`);
  if (report && report.ok === false) {
    systemAudio?.stop();
    if (daemon) await daemon.stop();
    app.exit(1);
    return report;
  }
  app.quit();
  return report;
}

function fatal(err) {
  const message = err && err.message ? err.message : String(err);
  console.error(`[gs-dot] ${message}`);
  if (SELFTEST) {
    try {
      fs.writeFileSync(
        REPORT_JSON,
        `${JSON.stringify({ ok: false, error: message, failedAt: new Date().toISOString() }, null, 2)}\n`,
      );
    } catch {
      /* best effort */
    }
    app.exit(1);
    return;
  }
  dialog.showErrorBox('GS Dot no pudo arrancar', message);
  app.quit();
}

// ---------------------------------------------------------------- permissions

function isLocalOrigin(rawUrl, baseUrl) {
  try {
    return new URL(rawUrl).origin === new URL(baseUrl).origin;
  } catch {
    return false;
  }
}

function configureSession(daemon) {
  const { baseUrl } = daemon;
  const ses = session.defaultSession;
  // Microphone stays allowed for the local daemon page only; 'display-capture'
  // is the permission getDisplayMedia asks for. Everything else is denied.
  const allowed = new Set(['media', 'display-capture']);

  ses.setPermissionRequestHandler((webContents, permission, callback, details) => {
    const requestingUrl = details?.requestingUrl || details?.securityOrigin || webContents?.getURL() || '';
    // isTrusted(): the port must still belong to the verified daemon at grant time.
    const granted = allowed.has(permission) && isLocalOrigin(requestingUrl, baseUrl) && daemon.isTrusted();
    if (!granted) log(`permiso denegado: ${permission} (${requestingUrl || 'origen desconocido'})`);
    callback(granted);
  });

  ses.setPermissionCheckHandler((webContents, permission, requestingOrigin) => {
    return allowed.has(permission) && isLocalOrigin(requestingOrigin, baseUrl) && daemon.isTrusted();
  });

  // getDisplayMedia inside Electron has no picker: we answer with the primary
  // screen. Audio loopback is Windows-only (see LOOPBACK_AUDIO)
  ses.setDisplayMediaRequestHandler(async (request, callback) => {
    try {
      const sources = await desktopCapturer.getSources({
        types: ['screen'],
        thumbnailSize: { width: 0, height: 0 },
      });
      const primary = sources[0];
      if (!primary) {
        log('no encontré pantallas para capturar');
        callback(null);
        return;
      }
      const streams = { video: primary };
      if (request.audioRequested && LOOPBACK_AUDIO) streams.audio = 'loopback';
      log(
        `getDisplayMedia: pantalla "${primary.name}"` +
          (request.audioRequested
            ? LOOPBACK_AUDIO
              ? ' + audio loopback'
              : ' + audio pedido pero no disponible en esta plataforma'
            : ''),
      );
      callback(streams);
    } catch (err) {
      log(`getDisplayMedia falló: ${err.message}`);
      callback(null);
    }
  });
}

// ---------------------------------------------------------------- window

function isOnSomeDisplay(bounds) {
  return screen.getAllDisplays().some((display) => {
    const area = display.workArea;
    return (
      bounds.x < area.x + area.width &&
      bounds.x + bounds.width > area.x &&
      bounds.y < area.y + area.height &&
      bounds.y + bounds.height > area.y
    );
  });
}

function createOverlayWindow() {
  const userDataDir = app.getPath('userData');
  const saved = loadWindowState(userDataDir);
  const initial = saved && isOnSomeDisplay(saved) ? saved : { width: 900, height: 520 };

  const overlay = new BrowserWindow({
    ...initial,
    minWidth: 420,
    minHeight: 240,
    show: false,
    frame: false,
    resizable: true,
    skipTaskbar: true,
    alwaysOnTop: true,
    transparent: TRANSPARENT,
    backgroundColor: TRANSPARENT ? '#00000000' : '#120d12',
    title: 'GS Dot',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      spellcheck: false,
    },
  });

  // 'screen-saver' keeps the panel above full-screen apps; on Linux it maps to
  // the highest X11 stacking level available to the WM.
  overlay.setAlwaysOnTop(true, 'screen-saver');
  overlay.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  overlay.setMenuBarVisibility(false);

  overlay.on('close', (event) => {
    if (quitting) return;
    event.preventDefault();
    overlay.hide();
    refreshTrayMenu();
  });
  overlay.on('resize', scheduleSaveBounds);
  overlay.on('move', scheduleSaveBounds);

  return overlay;
}

function scheduleSaveBounds() {
  clearTimeout(saveBoundsTimer);
  saveBoundsTimer = setTimeout(saveBounds, 400);
}

function saveBounds() {
  if (!win || win.isDestroyed()) return;
  saveWindowState(app.getPath('userData'), win.getBounds());
}

function loadOverlay() {
  const url = `${daemon.baseUrl}${PANEL_URL_SUFFIX}`;
  if (!daemon.isTrusted()) {
    return Promise.reject(new Error(`${daemon.baseUrl} ya no es el daemon verificado de GS Dot; no cargo el panel.`));
  }
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`El panel no cargó en 30 s: ${url}`)), 30_000);
    win.webContents.once('did-finish-load', () => {
      clearTimeout(timer);
      resolve();
    });
    win.webContents.once('did-fail-load', (event, code, description, validatedURL, isMainFrame) => {
      if (!isMainFrame) return;
      clearTimeout(timer);
      reject(new Error(`No pude cargar ${validatedURL}: ${description} (${code})`));
    });
    win.loadURL(url).catch((err) => {
      clearTimeout(timer);
      reject(err);
    });
  });
}

function showOverlay() {
  if (!win || win.isDestroyed()) return;
  win.show();
  win.moveTop();
  win.focus();
  refreshTrayMenu();
}

function hideOverlay() {
  if (!win || win.isDestroyed()) return;
  win.hide();
  refreshTrayMenu();
}

function toggleOverlay() {
  if (!win || win.isDestroyed()) return;
  if (win.isVisible()) hideOverlay();
  else showOverlay();
}

// ---------------------------------------------------------------- tray + shortcut

function createTray() {
  try {
    tray = new Tray(createTrayIcon());
  } catch (err) {
    // A desktop without a system tray is still usable through the shortcut.
    log(`no pude crear el icono del tray: ${err.message}`);
    return;
  }
  tray.setToolTip('GS Dot · transcriptor');
  tray.on('click', toggleOverlay);
  refreshTrayMenu();
}

function refreshTrayMenu() {
  if (!tray) return;
  const visible = Boolean(win && !win.isDestroyed() && win.isVisible());
  tray.setContextMenu(
    Menu.buildFromTemplate([
      {
        label: visible ? 'Ocultar panel' : 'Mostrar panel',
        accelerator: activeShortcut || undefined,
        click: toggleOverlay,
      },
      { label: 'Abrir en el navegador', click: () => shell.openExternal(daemon.baseUrl) },
      { type: 'separator' },
      { label: 'Salir', click: () => app.quit() },
    ]),
  );
}

function registerShortcut(accelerator) {
  const attempt = (accel) => {
    try {
      return globalShortcut.register(accel, toggleOverlay);
    } catch (err) {
      log(`atajo inválido ${accel}: ${err.message}`);
      return false;
    }
  };

  if (attempt(accelerator)) {
    activeShortcut = accelerator;
    log(`atajo global: ${accelerator}`);
    return true;
  }
  if (accelerator !== DEFAULT_SHORTCUT && attempt(DEFAULT_SHORTCUT)) {
    activeShortcut = DEFAULT_SHORTCUT;
    log(`no pude registrar ${accelerator}; uso el atajo por defecto ${DEFAULT_SHORTCUT}`);
    return true;
  }
  activeShortcut = null;
  log(`no pude registrar el atajo ${accelerator}; abre el panel desde el tray`);
  return false;
}

// ---------------------------------------------------------------- preload IPC

ipcMain.on('gs-dot:hide', (event) => {
  if (!isFromOverlay(event)) return;
  hideOverlay();
});

ipcMain.on('gs-dot:quit', (event) => {
  if (!isFromOverlay(event)) return;
  app.quit();
});

function isFromOverlay(event) {
  if (!daemon) return false;
  try {
    return isLocalOrigin(event.senderFrame?.url || event.sender.getURL(), daemon.baseUrl);
  } catch {
    return false;
  }
}
