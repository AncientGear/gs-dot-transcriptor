'use strict';

// The daemon's access key, from the shell's side (S2).
//
// The shell never trusts "something answers /health on the port": it reads the
// key file the daemon wrote and asks the daemon to prove it holds the same key,
// with a fresh random nonce every time (`POST /api/auth/challenge` ->
// HMAC-SHA256(key, nonce)). An impostor listening on the port cannot answer:
// relaying the request needs the Bearer key it does not have, replaying an old
// answer fails because the nonce is new, and inventing one fails the compare.

const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const CHALLENGE_PATH = '/api/auth/challenge';
const DEFAULT_TIMEOUT_MS = 3_000;

/** ``GS_DOT_CONFIG_DIR``, else ``$XDG_CONFIG_HOME/gs-dot``, else ``~/.config/gs-dot``. */
function defaultConfigDir(env = process.env, homedir = os.homedir) {
  const override = (env.GS_DOT_CONFIG_DIR || '').trim();
  if (override) return path.resolve(expandHome(override, homedir()));
  const base = (env.XDG_CONFIG_HOME || '').trim() || path.join(homedir(), '.config');
  return path.join(base, 'gs-dot');
}

/** The daemon's key file: ``<config dir>/token``. */
function defaultTokenFile(env = process.env, homedir = os.homedir) {
  return path.join(defaultConfigDir(env, homedir), 'token');
}

function expandHome(file, home) {
  if (file === '~') return home;
  if (file.startsWith('~/')) return path.join(home, file.slice(2));
  return file;
}

/** Read the key file; fails loudly instead of starting without a key. */
function readToken(tokenFile) {
  let raw;
  try {
    raw = fs.readFileSync(tokenFile, 'utf8');
  } catch (err) {
    throw new Error(`No pude leer la clave de acceso en ${tokenFile}: ${err.message}`);
  }
  const token = raw.trim();
  if (!token) {
    throw new Error(`La clave de acceso en ${tokenFile} está vacía; bórrala para que el daemon cree otra.`);
  }
  return token;
}

function challengeHmac(token, nonce) {
  return crypto.createHmac('sha256', Buffer.from(token, 'utf8')).update(Buffer.from(nonce, 'utf8')).digest('hex');
}

function freshNonce() {
  return crypto.randomBytes(32).toString('hex');
}

function sameOrigin(rawUrl, baseUrl) {
  try {
    return new URL(rawUrl).origin === new URL(baseUrl).origin;
  } catch {
    return false;
  }
}

function elapsedMs(started) {
  return Number(process.hrtime.bigint() - started) / 1e6;
}

/**
 * Ask the daemon to answer a fresh nonce and compare it with our own copy.
 * Never throws: returns `{ok, reason, ms, nonce?, status?}`.
 */
async function verifyDaemon({ baseUrl, token, nonce = freshNonce(), timeoutMs = DEFAULT_TIMEOUT_MS, fetchImpl = fetch }) {
  const started = process.hrtime.bigint();
  if (!token) return { ok: false, reason: 'no hay clave de acceso para verificar', ms: elapsedMs(started) };

  const url = new URL(CHALLENGE_PATH, baseUrl).toString();
  let res;
  try {
    res = await fetchImpl(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify({ nonce }),
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch (err) {
    return { ok: false, reason: `challenge failed: ${err.message}`, ms: elapsedMs(started), nonce };
  }
  if (!res.ok) {
    return { ok: false, reason: `challenge refused (HTTP ${res.status})`, ms: elapsedMs(started), status: res.status, nonce };
  }
  const body = await res.json().catch(() => null);
  const answer = body && typeof body.hmac === 'string' ? body.hmac : '';
  const expected = challengeHmac(token, nonce);
  const got = Buffer.from(answer, 'utf8');
  const want = Buffer.from(expected, 'utf8');
  const ok = got.length === want.length && crypto.timingSafeEqual(got, want);
  return {
    ok,
    reason: ok ? 'el daemon demostró tener la clave' : 'la respuesta no coincide con la clave',
    ms: elapsedMs(started),
    status: res.status,
    nonce,
  };
}

module.exports = {
  CHALLENGE_PATH,
  challengeHmac,
  defaultConfigDir,
  defaultTokenFile,
  expandHome,
  freshNonce,
  readToken,
  sameOrigin,
  verifyDaemon,
};
