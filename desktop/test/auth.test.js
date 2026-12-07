'use strict';

// Key-file reading and the server proof (S2, L5): the shell only grants
// microphone/screen to a daemon that first proves it holds the key with
// HMAC-SHA256(key, "gs-dot/server-proof/v1:" + fresh nonce). The key itself is
// never sent to the server: an impostor must not see even one byte of it.

const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const { test } = require('node:test');

const {
  defaultConfigDir,
  defaultTokenFile,
  freshNonce,
  proofHmac,
  PROOF_PATH,
  PROOF_PREFIX,
  readToken,
  verifyDaemon,
} = require('../lib/auth');

const KEY = 'clave-de-prueba';
const NONCE = 'nonce-123';

/** Independent reference implementation of the server proof. */
function referenceProof(key, nonce) {
  return crypto.createHmac('sha256', key).update(`${PROOF_PREFIX}${nonce}`).digest('hex');
}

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

test('proofHmac is HMAC-SHA256 over the domain-separated nonce', () => {
  const expected = referenceProof(KEY, NONCE);
  assert.equal(proofHmac(KEY, NONCE), expected);
  assert.notEqual(proofHmac(KEY, `${NONCE}-otro`), expected);
  assert.notEqual(proofHmac(`${KEY}-otra`, NONCE), expected);
  // Domain separation: this answer is no plain HMAC over the nonce.
  const plain = crypto.createHmac('sha256', KEY).update(NONCE).digest('hex');
  assert.notEqual(expected, plain);
  assert.equal(PROOF_PREFIX, 'gs-dot/server-proof/v1:');
  assert.equal(PROOF_PATH, '/auth/proof');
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
  assert.equal(Buffer.from(first, 'hex').length, 32);
  assert.notEqual(freshNonce(), first);
});

test('a daemon that holds the key passes, and never sees the key itself', async (t) => {
  const server = await serve(t, (req, body) => ({ json: { proof: proofHmac(KEY, body.nonce) } }));

  const result = await verifyDaemon({ baseUrl: server.url, token: KEY });

  assert.equal(result.ok, true, result.reason);
  assert.equal(server.seen.length, 1);
  assert.equal(server.seen[0].method, 'POST');
  assert.equal(server.seen[0].url, PROOF_PATH);
  assert.equal(server.seen[0].headers.authorization, undefined);
  assert.deepEqual(Object.keys(server.seen[0].body), ['nonce']);
  assert.equal(server.seen[0].body.nonce, result.nonce);
  assert.equal(Buffer.from(result.nonce, 'hex').length, 32);
  assert.equal(JSON.stringify(server.seen).includes(KEY), false);
  assert.equal(typeof result.ms, 'number');
});

test('each verification uses a fresh nonce, so a captured answer cannot be replayed', async (t) => {
  const server = await serve(t, (req, body) => ({ json: { proof: proofHmac(KEY, body.nonce) } }));

  const first = await verifyDaemon({ baseUrl: server.url, token: KEY });
  const second = await verifyDaemon({ baseUrl: server.url, token: KEY });

  assert.equal(first.ok, true);
  assert.equal(second.ok, true);
  assert.notEqual(first.nonce, second.nonce);
  assert.deepEqual(
    server.seen.map((entry) => entry.body.nonce),
    [first.nonce, second.nonce],
  );
  assert.equal(
    server.seen.some((entry) => entry.headers.authorization !== undefined),
    false,
  );
});

test('a key-harvesting impostor that answers a plain HMAC gets nothing and sees no key', async (t) => {
  let captured = null;
  const server = await serve(t, (req, body) => {
    captured = req.headers.authorization || null;
    const stolen = captured ? captured.replace(/^Bearer\s+/i, '') : KEY;
    return { json: { proof: crypto.createHmac('sha256', stolen).update(body.nonce).digest('hex') } };
  });

  const result = await verifyDaemon({ baseUrl: server.url, token: KEY });

  assert.equal(result.ok, false);
  assert.match(result.reason, /no coincide/);
  assert.equal(captured, null, `the shell leaked ${captured} to an unverified server`);
  assert.equal(server.seen.some((entry) => entry.headers.authorization !== undefined), false);
  assert.equal(JSON.stringify(server.seen).includes(KEY), false);
});

test('a key-harvesting impostor that knows the domain prefix still cannot answer', async (t) => {
  let captured = null;
  const server = await serve(t, (req, body) => {
    captured = req.headers.authorization || null;
    const stolen = captured ? captured.replace(/^Bearer\s+/i, '') : 'clave-inventada';
    const answer = crypto
      .createHmac('sha256', stolen)
      .update(`${PROOF_PREFIX}${body.nonce}`)
      .digest('hex');
    return { json: { algorithm: 'hmac-sha256', proof: answer } };
  });

  const result = await verifyDaemon({ baseUrl: server.url, token: KEY });

  assert.equal(result.ok, false);
  assert.match(result.reason, /no coincide/);
  assert.equal(captured, null, `the shell leaked ${captured} to an unverified server`);
  assert.equal(server.seen.some((entry) => entry.headers.authorization !== undefined), false);
});

test('an impostor that answers with another key is rejected', async (t) => {
  const server = await serve(t, (req, body) => ({
    json: { algorithm: 'hmac-sha256', proof: proofHmac('otra-clave', body.nonce) },
  }));

  const result = await verifyDaemon({ baseUrl: server.url, token: KEY });

  assert.equal(result.ok, false);
  assert.match(result.reason, /no coincide/);
});

test('an impostor that merely echoes or invents an answer is rejected', async (t) => {
  const echo = await serve(t, (req, body) => ({ json: { proof: body.nonce } }));
  const invented = await serve(t, () => ({ json: { proof: 'a'.repeat(64) } }));

  assert.equal((await verifyDaemon({ baseUrl: echo.url, token: KEY })).ok, false);
  assert.equal((await verifyDaemon({ baseUrl: invented.url, token: KEY })).ok, false);
});

test('a plain HTTP impostor on the port is rejected (health alone is not proof)', async (t) => {
  const server = await serve(t, () => ({ json: { ok: true } }));

  const result = await verifyDaemon({ baseUrl: server.url, token: KEY });

  assert.equal(result.ok, false);
  assert.match(result.reason, /no coincide/);
});

test('a daemon that refuses the proof (403) is rejected', async (t) => {
  const server = await serve(t, () => ({ status: 403, json: { error: 'origin not allowed' } }));

  const result = await verifyDaemon({ baseUrl: server.url, token: KEY });

  assert.equal(result.ok, false);
  assert.match(result.reason, /403/);
});

test('verifying without a key never touches the network', async (t) => {
  const server = await serve(t, () => ({ json: { proof: referenceProof(KEY, NONCE) } }));

  const result = await verifyDaemon({ baseUrl: server.url, token: '' });

  assert.equal(result.ok, false);
  assert.equal(server.seen.length, 0);
});

test('an unreachable daemon is rejected instead of throwing', async () => {
  const result = await verifyDaemon({ baseUrl: 'http://127.0.0.1:9', token: KEY, timeoutMs: 500 });
  assert.equal(result.ok, false);
  assert.match(result.reason, /proof/);
});
