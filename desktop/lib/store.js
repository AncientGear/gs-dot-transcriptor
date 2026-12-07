'use strict';

// Small JSON stores in Electron's userData dir: settings.json (the global
// shortcut) and window-state.json (overlay position/size).

const fs = require('node:fs');
const path = require('node:path');

const DEFAULT_SHORTCUT = 'Control+Alt+Space';

function readJson(file) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch {
    return null;
  }
}

function writeJson(file, value) {
  try {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, `${JSON.stringify(value, null, 2)}\n`);
  } catch (err) {
    console.error(`[gs-dot] no pude escribir ${file}: ${err.message}`);
  }
}

/** A daemon base URL without trailing slashes, so `/?shell=desktop` never doubles. */
function normalizeDaemonUrl(value) {
  const text = (typeof value === 'string' ? value : '').trim();
  const trimmed = text.replace(/\/+$/, '');
  return trimmed || null;
}

/**
 * Read settings.json, creating it with defaults on first run.
 * The file is hand-edited; there is no settings UI for it.
 *
 * `daemonUrl` and `tokenFile` are optional (S2): they let the shell attach to a
 * daemon it does not run itself, for example one published from Docker.
 */
function loadSettings(userDataDir) {
  const file = path.join(userDataDir, 'settings.json');
  const missing = !fs.existsSync(file);
  const raw = readJson(file);
  if (missing) writeJson(file, { shortcut: DEFAULT_SHORTCUT });
  const shortcut =
    raw && typeof raw.shortcut === 'string' && raw.shortcut.trim() ? raw.shortcut.trim() : DEFAULT_SHORTCUT;
  const text = (value) => (typeof value === 'string' && value.trim() ? value.trim() : null);
  return {
    file,
    shortcut,
    daemonUrl: normalizeDaemonUrl(raw && raw.daemonUrl),
    tokenFile: text(raw && raw.tokenFile),
  };
}

function loadWindowState(userDataDir) {
  const state = readJson(path.join(userDataDir, 'window-state.json'));
  if (!state) return null;
  const { x, y, width, height } = state;
  const numeric = [x, y, width, height].every((value) => typeof value === 'number' && Number.isFinite(value));
  if (!numeric || width < 200 || height < 120) return null;
  return { x, y, width, height };
}

function saveWindowState(userDataDir, bounds) {
  writeJson(path.join(userDataDir, 'window-state.json'), bounds);
}

module.exports = { DEFAULT_SHORTCUT, loadSettings, loadWindowState, normalizeDaemonUrl, saveWindowState };
