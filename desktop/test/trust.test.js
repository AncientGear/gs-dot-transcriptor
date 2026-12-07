'use strict';

// Review findings R1-002 / R4-002 / R3-002: the shell's trust answer combines the
// key proof with the local /proc defence, recovers after a transient failure,
// and no log line ever carries the key.

const assert = require('node:assert/strict');
const http = require('node:http');
const os = require('node:os');
const { test } = require('node:test');

const { proofHmac, redactToken } = require('../lib/auth');
const { Daemon } = require('../lib/daemon');

const KEY = 'k'.repeat(43);

async function proofServer(state) {
  const server = http.createServer((req, res) => {
    let body = '';
    req.on('data', (c) => (body += c));
    req.on('end', () => {
      const nonce = body ? JSON.parse(body).nonce : '';
      res.setHeader('content-type', 'application/json');
      if (!state.up) { res.statusCode = 503; res.end('{}'); return; }
      res.end(JSON.stringify({ algorithm: 'hmac-sha256', proof: proofHmac(KEY, nonce) }));
    });
  });
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  return server;
}

function attached(server) {
  const d = new Daemon({ repoRoot: os.tmpdir(), port: server.address().port, userDataDir: os.tmpdir() });
  d.mode = 'attached';
  return d;
}

test('a valid proof from a listener the local defence rejects is not trusted (R1-002)', async (t) => {
  const server = await proofServer({ up: true });
  t.after(() => server.close());
  const d = attached(server);
  d._localDefence = () => ({ ok: false, detail: 'otro proceso' });
  const result = await d.verifyKey(KEY);
  assert.equal(result.ok, false);
  assert.equal(result.proofOk, true);
  assert.equal(d.isTrusted(), false);
});

test('trust recovers on the next fresh proof after a transient failure (R4-002)', async (t) => {
  const state = { up: false };
  const server = await proofServer(state);
  t.after(() => server.close());
  const d = attached(server);
  d._localDefence = () => ({ ok: null });
  assert.equal((await d.verifyKey(KEY)).ok, false);
  state.up = true;
  assert.equal((await d.verifyKey(KEY)).ok, true);
  assert.equal(d.isTrusted(), true);
});

test('redactToken removes the key from any text (R3-002)', () => {
  const msg = `ERR_FAILED (-2) loading 'http://127.0.0.1:4318/?shell=desktop#token=${KEY}' and more`;
  const out = redactToken(msg);
  assert.ok(!out.includes(KEY));
  assert.match(out, /#token=…/);
  assert.match(out, /and more$/);
});
