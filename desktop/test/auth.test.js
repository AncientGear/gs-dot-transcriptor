'use strict';

// Key-file reading and the challenge that proves the daemon holds the key
// (S2): the shell only grants microphone/screen to a daemon that answers a
// fresh nonce with HMAC-SHA256(key, nonce).

const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const { test } = require('node:test');

const {
  challengeHmac,
  defaultConfigDir,
  defaultTokenFile,
  freshNonce,
  readToken,
  verifyDaemon,
} = require('../lib/auth');

const KEY = 'clave-de-prueba';
const NONCE = 'nonce-123';
// HMAC-SHA256("clave-de-prueba", "nonce-123")
const EXPECTED = '518f636420b3cad1512ae9d21047f7f37a864c6a077f27b7450f32999139ab81';

function tempDir(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gs-dot-auth-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

/** A throw-away HTTP server; `handler(req, body)` returns {status, json}. */
async function serve(t, handler) {
  const seen = [];
  const server = http.createServer((req, res) => {
    let raw = '';
    req.setEncoding('utf8');
    req.on('data', (chunk) => {
      raw += chunk;
    });
    req.on('end', () => {
      const body = raw ? JSON.parse(raw) : null;
      seen.push({ method: req.method, url: req.url, headers: req.headers, body });
      const { status = 200, json = {} } = handler(req, body);
      res.writeHead(status, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(json));
    });
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  t.after(() => new Promise((resolve) => server.close(resolve)));
  return { url: `http://127.0.0.1:${server.address().port}`, seen };
}

test('challengeHmac is HMAC-SHA256 over the nonce, keyed with the token string', () => {
  assert.equal(challengeHmac(KEY, NONCE), EXPECTED);
  assert.notEqual(challengeHmac(KEY, `${NONCE}-otro`), EXPECTED);
  assert.notEqual(challengeHmac(`${KEY}-otra`, NONCE), EXPECTED);
});

test('readToken trims the key file and reports the path when it cannot read it', (t) => {
  const dir = tempDir(t);
  const file = path.join(dir, 'token');
  fs.writeFileSync(file, `${KEY}\n`);

  assert.equal(readToken(file), KEY);

  fs.writeFileSync(file, '   \n');
  assert.throws(() => readToken(file), /vacía/);

  const missing = path.join(dir, 'no-existe');
  assert.throws(() => readToken(missing), new RegExp(missing.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
});

test('defaultTokenFile follows the daemon config dir', (t) => {
  const dir = tempDir(t);
  assert.equal(defaultConfigDir({ GS_DOT_CONFIG_DIR: dir }), dir);
  assert.equal(defaultTokenFile({ GS_DOT_CONFIG_DIR: dir }), path.join(dir, 'token'));
  assert.equal(
    defaultConfigDir({ XDG_CONFIG_HOME: dir }),
    path.join(dir, 'gs-dot'),
  );
  assert.equal(defaultConfigDir({}, () => dir), path.join(dir, '.config', 'gs-dot'));
});

test('freshNonce is a new 32-byte random hex string each time', () => {
  const first = freshNonce();
  assert.match(first, /^[0-9a-f]{64}$/);
  assert.notEqual(freshNonce(), first);
});

test('a daemon that holds the key passes the challenge', async (t) => {
  const server = await serve(t, (req, body) => ({ json: { hmac: challengeHmac(KEY, body.nonce) } }));

  const result = await verifyDaemon({ baseUrl: server.url, token: KEY });

  assert.equal(result.ok, true, result.reason);
  assert.equal(server.seen.length, 1);
  assert.equal(server.seen[0].method, 'POST');
  assert.equal(server.seen[0].url, '/api/auth/challenge');
  assert.equal(server.seen[0].headers.authorization, `Bearer ${KEY}`);
  assert.equal(server.seen[0].body.nonce, result.nonce);
  assert.equal(typeof result.ms, 'number');
});

test('each verification uses a fresh nonce, so a captured answer cannot be replayed', async (t) => {
  const server = await serve(t, (req, body) => ({ json: { hmac: challengeHmac(KEY, body.nonce) } }));

  const first = await verifyDaemon({ baseUrl: server.url, token: KEY });
  const second = await verifyDaemon({ baseUrl: server.url, token: KEY });

  assert.equal(first.ok, true);
  assert.equal(second.ok, true);
  assert.notEqual(first.nonce, second.nonce);
  assert.deepEqual(
    server.seen.map((entry) => entry.body.nonce),
    [first.nonce, second.nonce],
  );
});

test('an impostor that answers the challenge without the key is rejected', async (t) => {
  const server = await serve(t, (req, body) => ({
    json: { algorithm: 'hmac-sha256', hmac: challengeHmac('otra-clave', body.nonce) },
  }));

  const result = await verifyDaemon({ baseUrl: server.url, token: KEY });

  assert.equal(result.ok, false);
  assert.match(result.reason, /no coincide/);
});

test('an impostor that merely echoes or invents an answer is rejected', async (t) => {
  const echo = await serve(t, (req, body) => ({ json: { hmac: body.nonce } }));
  const invented = await serve(t, () => ({ json: { hmac: 'a'.repeat(64) } }));

  assert.equal((await verifyDaemon({ baseUrl: echo.url, token: KEY })).ok, false);
  assert.equal((await verifyDaemon({ baseUrl: invented.url, token: KEY })).ok, false);
});

test('a plain HTTP impostor on the port is rejected (health alone is not proof)', async (t) => {
  const server = await serve(t, () => ({ json: { ok: true } }));

  const result = await verifyDaemon({ baseUrl: server.url, token: KEY });

  assert.equal(result.ok, false);
  assert.match(result.reason, /no coincide/);
});

test('a daemon that refuses the challenge (401) is rejected', async (t) => {
  const server = await serve(t, () => ({ status: 401, json: { error: 'missing or invalid access key' } }));

  const result = await verifyDaemon({ baseUrl: server.url, token: KEY });

  assert.equal(result.ok, false);
  assert.match(result.reason, /401/);
});

test('verifying without a key never touches the network', async (t) => {
  const server = await serve(t, () => ({ json: { hmac: EXPECTED } }));

  const result = await verifyDaemon({ baseUrl: server.url, token: '' });

  assert.equal(result.ok, false);
  assert.equal(server.seen.length, 0);
});

test('an unreachable daemon is rejected instead of throwing', async () => {
  const result = await verifyDaemon({ baseUrl: 'http://127.0.0.1:9', token: KEY, timeoutMs: 500 });
  assert.equal(result.ok, false);
  assert.match(result.reason, /challenge/);
});
