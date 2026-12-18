'use strict';

// Permission policy (S2 / R1-002): only the daemon origin gets audio, never the
// camera, and never anything that is not microphone or screen capture.

const assert = require('node:assert/strict');
const { test } = require('node:test');

const { mediaTypes, permissionCheckDecision, permissionDecision, permissionGrant, sameOrigin } = require('../lib/permissions');

const BASE = 'http://127.0.0.1:4318';
const DAEMON = `${BASE}/?shell=desktop`;
const FOREIGN = 'https://evil.example/';

test('sameOrigin only matches the exact daemon origin', () => {
  assert.equal(sameOrigin(DAEMON, BASE), true);
  assert.equal(sameOrigin(FOREIGN, BASE), false);
  assert.equal(sameOrigin('http://127.0.0.1:4319/', BASE), false);
  assert.equal(sameOrigin('not a url', BASE), false);
});

test('mediaTypes reads the requested kinds from Electron details', () => {
  assert.deepEqual(mediaTypes({ mediaTypes: ['audio'] }), ['audio']);
  assert.deepEqual(mediaTypes({ mediaTypes: ['audio', 'video'] }), ['audio', 'video']);
  assert.deepEqual(mediaTypes({}), []);
  assert.deepEqual(mediaTypes(null), []);
  assert.deepEqual(mediaTypes({ mediaTypes: 'audio' }), []);
});

test('mediaTypes also reads the singular mediaType Electron passes to the check handler', () => {
  assert.deepEqual(mediaTypes({ mediaType: 'video' }), ['video']);
  assert.deepEqual(mediaTypes({ mediaType: 'audio' }), ['audio']);
  assert.deepEqual(mediaTypes({ mediaType: 'unknown' }), ['unknown']);
  assert.deepEqual(mediaTypes({ mediaType: 'Video' }), ['video']);
  assert.deepEqual(mediaTypes({ mediaType: 'video', mediaTypes: ['audio'] }), ['audio', 'video']);
});

test('microphone from the verified daemon is allowed', () => {
  const decision = permissionDecision({
    permission: 'media',
    details: { mediaTypes: ['audio'], requestingUrl: DAEMON },
    trusted: true,
    baseUrl: BASE,
  });
  assert.equal(decision.allowed, true, decision.reason);
});

test('screen capture from the verified daemon is allowed', () => {
  const decision = permissionDecision({
    permission: 'display-capture',
    details: { requestingUrl: DAEMON },
    trusted: true,
    baseUrl: BASE,
  });
  assert.equal(decision.allowed, true, decision.reason);
});

test('the camera is denied even from the daemon', () => {
  for (const mediaTypes of [['video'], ['audio', 'video']]) {
    const decision = permissionDecision({
      permission: 'media',
      details: { mediaTypes, requestingUrl: DAEMON },
      trusted: true,
      baseUrl: BASE,
    });
    assert.equal(decision.allowed, false, `${mediaTypes} should be denied`);
    assert.match(decision.reason, /cámara/);
  }
});

test('the camera is denied when Electron reports only the singular mediaType', () => {
  const decision = permissionDecision({
    permission: 'media',
    details: { mediaType: 'video', requestingUrl: DAEMON },
    trusted: true,
    baseUrl: BASE,
  });
  assert.equal(decision.allowed, false);
  assert.match(decision.reason, /cámara/);
});

test('an unknown media type keeps the audio-only semantics', () => {
  const decision = permissionDecision({
    permission: 'media',
    details: { mediaType: 'unknown', requestingUrl: DAEMON },
    trusted: true,
    baseUrl: BASE,
  });
  assert.equal(decision.allowed, true, decision.reason);
});

test('any other permission is denied', () => {
  for (const permission of ['geolocation', 'notifications', 'clipboard-read', 'midi']) {
    const decision = permissionDecision({
      permission,
      details: { requestingUrl: DAEMON },
      trusted: true,
      baseUrl: BASE,
    });
    assert.equal(decision.allowed, false, permission);
  }
});

test('a page from another origin gets nothing, even for audio', () => {
  const decision = permissionDecision({
    permission: 'media',
    details: { mediaTypes: ['audio'], requestingUrl: FOREIGN },
    trusted: true,
    baseUrl: BASE,
  });
  assert.equal(decision.allowed, false);
  assert.match(decision.reason, /origen/);
});

test('an unverified daemon gets nothing', () => {
  const decision = permissionDecision({
    permission: 'media',
    details: { mediaTypes: ['audio'], requestingUrl: DAEMON },
    trusted: false,
    baseUrl: BASE,
  });
  assert.equal(decision.allowed, false);
  assert.match(decision.reason, /verificar|verificado/);
});

test('darwin 15+ permission gate refuses display-capture outside the daemon origin', async () => {
  let proofs = 0;
  const denied = await permissionGrant({
    permission: 'display-capture', requestingUrl: FOREIGN, baseUrl: BASE,
    verifyProof: async () => { proofs += 1; return { ok: true }; },
  });
  assert.equal(denied.allowed, false);
  assert.match(denied.reason, /origen/);
  assert.equal(proofs, 0);
});

test('darwin 15+ permission gate forces a fresh key proof for every display-capture grant', async () => {
  const base = { permission: 'display-capture', requestingUrl: DAEMON, baseUrl: BASE };
  assert.equal(permissionCheckDecision({ ...base, trusted: true, requireFreshProof: true }).allowed, false);
  assert.equal(permissionCheckDecision({ ...base, trusted: true, requireFreshProof: false }).allowed, true);
  const seen = [];
  let ok = true;
  const verifyProof = async (reason) => { seen.push(reason); return { ok, reason: ok ? 'ok' : 'clave inválida' }; };
  const request = { ...base, verifyProof };
  assert.equal((await permissionGrant(request)).allowed, true);
  assert.equal((await permissionGrant(request)).allowed, true);
  assert.deepEqual(seen, ['permiso display-capture', 'permiso display-capture']);
  ok = false;
  const denied = await permissionGrant(request);
  assert.equal(denied.allowed, false);
  assert.match(denied.reason, /clave/);
  assert.equal(seen.length, 3);
});
