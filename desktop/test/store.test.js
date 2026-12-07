'use strict';

// settings.json: the global shortcut keeps its previous behaviour and the new
// `daemonUrl` / `tokenFile` keys (S2) are read as optional settings.

const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { test } = require('node:test');

const { DEFAULT_SHORTCUT, loadSettings, loadWindowState, saveWindowState } = require('../lib/store');

function tempDir(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gs-dot-store-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

test('first run creates settings.json with the default shortcut', (t) => {
  const dir = tempDir(t);

  const settings = loadSettings(dir);

  assert.equal(settings.shortcut, DEFAULT_SHORTCUT);
  assert.equal(settings.daemonUrl, null);
  assert.equal(settings.tokenFile, null);
  const saved = JSON.parse(fs.readFileSync(path.join(dir, 'settings.json'), 'utf8'));
  assert.deepEqual(saved, { shortcut: DEFAULT_SHORTCUT });
});

test('a hand-edited shortcut is kept and an invalid one falls back', (t) => {
  const dir = tempDir(t);
  const file = path.join(dir, 'settings.json');

  fs.writeFileSync(file, JSON.stringify({ shortcut: 'Super+Shift+D' }));
  assert.equal(loadSettings(dir).shortcut, 'Super+Shift+D');

  fs.writeFileSync(file, JSON.stringify({ shortcut: '   ' }));
  assert.equal(loadSettings(dir).shortcut, DEFAULT_SHORTCUT);
});

test('daemonUrl and tokenFile are read, trimmed and optional', (t) => {
  const dir = tempDir(t);
  const file = path.join(dir, 'settings.json');

  fs.writeFileSync(file, JSON.stringify({ daemonUrl: ' http://127.0.0.1:4318 ', tokenFile: '/tmp/token ' }));
  const settings = loadSettings(dir);
  assert.equal(settings.daemonUrl, 'http://127.0.0.1:4318');
  assert.equal(settings.tokenFile, '/tmp/token');

  fs.writeFileSync(file, JSON.stringify({ daemonUrl: 42, tokenFile: null }));
  assert.equal(loadSettings(dir).daemonUrl, null);
  assert.equal(loadSettings(dir).tokenFile, null);
});

test('daemonUrl loses its trailing slashes so the panel URL has no double slash', (t) => {
  const dir = tempDir(t);
  const file = path.join(dir, 'settings.json');

  for (const [raw, expected] of [
    ['http://127.0.0.1:4318/', 'http://127.0.0.1:4318'],
    ['http://127.0.0.1:4318///', 'http://127.0.0.1:4318'],
    ['https://dot.example/gs/', 'https://dot.example/gs'],
    ['http://127.0.0.1:4318', 'http://127.0.0.1:4318'],
  ]) {
    fs.writeFileSync(file, JSON.stringify({ daemonUrl: raw }));
    const settings = loadSettings(dir);
    assert.equal(settings.daemonUrl, expected, raw);
    assert.equal(`${settings.daemonUrl}/?shell=desktop`.includes('//?'), false, raw);
  }
});

test('window state still round-trips and ignores broken values', (t) => {
  const dir = tempDir(t);

  assert.equal(loadWindowState(dir), null);
  saveWindowState(dir, { x: 10, y: 20, width: 900, height: 520 });
  assert.deepEqual(loadWindowState(dir), { x: 10, y: 20, width: 900, height: 520 });

  fs.writeFileSync(path.join(dir, 'window-state.json'), JSON.stringify({ width: 10, height: 10 }));
  assert.equal(loadWindowState(dir), null);
});
