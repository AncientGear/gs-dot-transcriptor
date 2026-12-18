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

const { app, BrowserWindow, Tray, Menu, globalShortcut, session, ipcMain, dialog, screen, desktopCapturer } =
  require('electron');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const { Daemon } = require('./lib/daemon');
const { DEFAULT_SHORTCUT, loadSettings, loadWindowState, normalizeDaemonUrl, saveWindowState } = require('./lib/store');
const { defaultTokenFile, expandHome, readToken, redactToken, sameOrigin } = require('./lib/auth');
const { permissionCheckDecision, permissionGrant } = require('./lib/permissions');
const { displayAudioForRequest, displayMediaPolicy } = require('./lib/display-media');
const { createAppIcon, createTrayIcon } = require('./lib/icon');
const { isShown, minimizeToDock, onRestored, revealWindow } = require('./lib/window');
const { runSelfTest, REPORT_JSON, REPORT_PNG } = require('./lib/selftest');
const { SystemAudioBridge } = require('./lib/system-audio');

const REPO_ROOT = path.resolve(__dirname, '..');
const PORT = Number(process.env.GS_DOT_PORT || 4318);
const SELFTEST = process.env.GS_DOT_SELFTEST === '1';
const TRANSPARENT = process.env.GS_DOT_TRANSPARENT === '1';
// System-audio capture differs per platform (see lib/display-media.js and
// README.md): Windows and macOS 13-14 grant Electron's display-media loopback
// (macOS 14.2+ uses CoreAudio Tap and its TCC permission); on Linux the shell
// provides a PipeWire virtual source instead (lib/system-audio.js).
const SYSTEM_VERSION = (() => {
  try {
    return typeof process.getSystemVersion === 'function' ? process.getSystemVersion() : '';
  } catch {
    return '';
  }
})();
const DISPLAY_MEDIA_POLICY = displayMediaPolicy(process.platform, SYSTEM_VERSION, {
  forceLoopback: process.env.GS_DOT_LOOPBACK === '1',
});
const LOOPBACK_AUDIO = DISPLAY_MEDIA_POLICY.loopback;
const PANEL_URL_SUFFIX = '/?shell=desktop';
const MACOS_VERSION_PARAM =
  process.platform === 'darwin' && SYSTEM_VERSION ? `&macos=${encodeURIComponent(SYSTEM_VERSION)}` : '';

// Every line goes through redactToken: no log line may ever carry the access key (R3-002).
const log = (...args) => console.log('[gs-dot]', ...args.map((a) => (typeof a === 'string' ? redactToken(a) : a)));

// Never let the key reach a log: the panel URL carries it once, in the hash.
const sanitizeUrl = (value) => redactToken(value || '');

let daemon = null;
let systemAudio = null;
let win = null;
let tray = null;
let settings = null;
let activeShortcut = null;
let quitting = false;
let saveBoundsTimer = null;
let tokenFile = null; // where the daemon's access key lives (S2)
let accessToken = null; // the key itself, kept only in memory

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
  settings = loadSettings(userDataDir);
  // A configured daemon (env or settings.json) is attached to, never replaced:
  // it may be a container whose key file we read elsewhere (S2/S4). Trailing
  // slashes are stripped so the panel URL never becomes `//?shell=desktop`.
  const configuredUrl = normalizeDaemonUrl(process.env.GS_DOT_URL) || settings.daemonUrl || '';
  tokenFile = expandHome(
    (process.env.GS_DOT_TOKEN_FILE || '').trim() || settings.tokenFile || defaultTokenFile(),
    os.homedir(),
  );
  daemon = new Daemon({
    repoRoot: REPO_ROOT,
    port: PORT,
    userDataDir,
    baseUrl: configuredUrl || undefined,
    allowSpawn: !configuredUrl,
  });
  if (SELFTEST) log(`selftest activo; reporte en ${REPORT_JSON} y captura en ${REPORT_PNG}`);

  await daemon.start();
  log(`daemon ${daemon.mode === 'attached' ? 'ya estaba corriendo, me conecto' : 'arrancado por la app'}: ${daemon.baseUrl}`);
  if (daemon.mode === 'spawned') log(`log del daemon: ${daemon.logFile}`);

  const proof = await verifyAccess('arranque');
  if (!proof.ok) {
    throw new Error(
      `No pude verificar que ${daemon.baseUrl} sea el daemon de GS Dot con la clave de ${tokenFile}:\n` +
        `${proof.reason}\n\nRevisa que la clave corresponda a ese daemon (S2, README).`,
    );
  }
  log(
    `daemon verificado con la clave (${proof.ms.toFixed(1)} ms; ` +
      `defensa local: ${proof.local.detail}); clave en ${tokenFile}`,
  );

  configureSession(daemon);

  // Give the renderer a system-audio input device before the page is loaded.
  systemAudio = new SystemAudioBridge({ log });
  await systemAudio.start();

  win = createOverlayWindow();
  createTray();
  const registered = registerShortcut(settings.shortcut);

  try {
    // Drop any panel files cached by an older shell (they were served without
    // Cache-Control and could outlive an update); the daemon now sends no-cache.
    await win.webContents.session.clearCache().catch((err) => log(`no pude limpiar la caché: ${err.message}`));
    await loadOverlay();
    log(`panel cargado: ${sanitizeUrl(win.webContents.getURL())}`);
    // Opened from the launcher: show the panel right away (Ctrl+Alt+Space hides/shows it later).
    if (!SELFTEST && !process.env.GS_DOT_START_HIDDEN) showOverlay();
  } catch (err) {
    if (SELFTEST) {
      await finishSelfTest(registered, err);
      return;
    }
    throw err;
  }

  if (SELFTEST) await finishSelfTest(registered);
}

/** Re-read the key and prove the daemon holds it. Used before the load and on every grant. */
async function verifyAccess(reason) {
  accessToken = readToken(tokenFile);
  const proof = await daemon.verifyKey(accessToken);
  if (!proof.ok) log(`clave de acceso no verificada (${reason}): ${proof.reason}`);
  return proof;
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
    tokenFile,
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
  const message = redactToken(err && err.message ? err.message : String(err));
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

function configureSession(daemon) {
  const { baseUrl } = daemon;
  const ses = session.defaultSession;

  ses.setPermissionRequestHandler((webContents, permission, callback, details) => {
    const requestingUrl = details?.requestingUrl || details?.securityOrigin || webContents?.getURL() || '';
    // Kind/origin are checked here and every allowed grant takes a fresh proof
    // (never the cached check), so a transient failure does not block media forever.
    permissionGrant({ permission, details, requestingUrl, baseUrl, verifyProof: verifyAccess })
      .then((decision) => {
        if (!decision.allowed) log(`permiso denegado: ${permission} (${decision.reason})`);
        callback(decision.allowed);
      })
      .catch((err) => {
        log(`permiso denegado: ${permission} (${err.message})`);
        callback(false);
      });
  });

  ses.setPermissionCheckHandler((webContents, permission, requestingOrigin, details) => {
    // Electron calls this synchronously: it can only consult the last proof.
    // On macOS 15+ the system picker skips the display-media handler, so force
    // media grants through the request handler and its fresh proof.
    const decision = permissionCheckDecision({
      permission,
      details,
      requestingUrl: requestingOrigin,
      trusted: daemon.isTrusted(),
      baseUrl,
      requireFreshProof: DISPLAY_MEDIA_POLICY.useSystemPicker,
    });
    return decision.allowed;
  });

  // getDisplayMedia: macOS 15+ uses the native system picker (the handler is
  // skipped; permission handlers enforce origin + fresh key proof). Otherwise
  // we answer with the primary screen and loopback on Windows and macOS 13-14.
  ses.setDisplayMediaRequestHandler(async (request, callback) => {
    try {
      const origin = request.securityOrigin || request.frame?.url || '';
      if (!sameOrigin(origin, baseUrl)) {
        log(`getDisplayMedia denegado: origen ${origin || 'desconocido'}`);
        callback(null);
        return;
      }
      const proof = await verifyAccess('captura de pantalla');
      if (!proof.ok) {
        log(`getDisplayMedia denegado: ${proof.reason}`);
        callback(null);
        return;
      }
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
      const audio = displayAudioForRequest(DISPLAY_MEDIA_POLICY, request.audioRequested);
      if (audio) streams.audio = audio;
      const unavailable =
        process.platform === 'darwin' && DISPLAY_MEDIA_POLICY.reason
          ? ` (${DISPLAY_MEDIA_POLICY.reason})`
          : '';
      log(
        `getDisplayMedia: pantalla "${primary.name}"` +
          (request.audioRequested
            ? audio
              ? ` + audio ${audio}`
              : ` + audio pedido pero no disponible en esta plataforma${unavailable}`
            : ''),
      );
      callback(streams);
    } catch (err) {
      log(`getDisplayMedia falló: ${err.message}`);
      callback(null);
    }
  }, { useSystemPicker: DISPLAY_MEDIA_POLICY.useSystemPicker });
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
    icon: createAppIcon(), // shown in the dock while the panel is minimized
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
  overlay.on('restore', () => {
    onRestored(overlay);
    refreshTrayMenu();
  });
  overlay.on('minimize', refreshTrayMenu);
  overlay.on('resize', scheduleSaveBounds);
  overlay.on('move', scheduleSaveBounds);

  // The panel is the daemon page: it may not navigate away, and it may not open
  // windows (the key lives in its URL hash; a foreign page must never see it).
  const blockNavigation = (event, url) => {
    if (sameOrigin(url, daemon.baseUrl)) return;
    log(`navegación bloqueada: ${sanitizeUrl(url)}`);
    if (event && typeof event.preventDefault === 'function') event.preventDefault();
  };
  overlay.webContents.on('will-navigate', blockNavigation);
  overlay.webContents.on('will-redirect', blockNavigation);
  overlay.webContents.setWindowOpenHandler(({ url }) => {
    log(`ventana emergente bloqueada: ${sanitizeUrl(url)}`);
    return { action: 'deny' };
  });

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

async function loadOverlay() {
  const proof = await verifyAccess('cargar el panel');
  if (!proof.ok) {
    throw new Error(
      `${daemon.baseUrl} no demostró tener la clave de acceso (${proof.reason}); no cargo el panel.`,
    );
  }
  // The key travels in the hash: the UI stores it in sessionStorage and removes
  // it from the address bar; it is never sent as part of the page request.
  const url = `${daemon.baseUrl}${PANEL_URL_SUFFIX}${MACOS_VERSION_PARAM}#token=${encodeURIComponent(accessToken)}`;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`El panel no cargó en 30 s: ${sanitizeUrl(url)}`)), 30_000);
    win.webContents.once('did-finish-load', () => {
      clearTimeout(timer);
      resolve();
    });
    win.webContents.once('did-fail-load', (event, code, description, validatedURL, isMainFrame) => {
      if (!isMainFrame) return;
      clearTimeout(timer);
      reject(new Error(`No pude cargar ${sanitizeUrl(validatedURL)}: ${description} (${code})`));
    });
    win.loadURL(url).catch((err) => {
      clearTimeout(timer);
      reject(new Error(redactToken(err && err.message ? err.message : String(err))));
    });
  });
}

function showOverlay() {
  if (!win || win.isDestroyed()) return;
  revealWindow(win);
  refreshTrayMenu();
}

function hideOverlay() {
  if (!win || win.isDestroyed()) return;
  win.setSkipTaskbar(true);
  win.hide();
  refreshTrayMenu();
}

/** The panel's ⌄ button: minimize to the dock, so one click brings it back. */
function minimizeOverlay() {
  if (!win || win.isDestroyed()) return;
  minimizeToDock(win);
  refreshTrayMenu();
}

function toggleOverlay() {
  if (!win || win.isDestroyed()) return;
  if (isShown(win)) hideOverlay();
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
  const visible = isShown(win);
  tray.setContextMenu(
    Menu.buildFromTemplate([
      {
        label: visible ? 'Ocultar panel' : 'Mostrar panel',
        accelerator: activeShortcut || undefined,
        click: toggleOverlay,
      },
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
  minimizeOverlay();
});

ipcMain.on('gs-dot:quit', (event) => {
  if (!isFromOverlay(event)) return;
  app.quit();
});

// The panel started without its key (a fresh page context lost the URL hash and
// sessionStorage). Reload it through loadOverlay(), which re-proves the daemon
// first; throttled so a daemon that keeps failing the proof cannot cause a loop.
let lastKeyRequest = 0;
ipcMain.on('gs-dot:request-key', (event) => {
  if (!isFromOverlay(event) || !win || event.sender !== win.webContents) return;
  const now = Date.now();
  if (now - lastKeyRequest < 10_000) return;
  lastKeyRequest = now;
  log('el panel perdió la clave de acceso; lo recargo con la clave');
  loadOverlay().catch((err) => log(`no pude recargar el panel con la clave: ${err.message}`));
});

function isFromOverlay(event) {
  if (!daemon) return false;
  try {
    return sameOrigin(event.senderFrame?.url || event.sender.getURL(), daemon.baseUrl);
  } catch {
    return false;
  }
}
