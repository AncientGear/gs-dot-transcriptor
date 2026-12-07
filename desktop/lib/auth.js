'use strict';

// The daemon's access key, from the shell's side (S2, L5).
//
// The shell never trusts "something answers /health on the port", and it never
// sends the key to a server that has not proved anything yet: it reads the key
// file the daemon wrote and asks the daemon to prove possession first with a
// fresh random nonce over an unauthenticated endpoint,
// `POST /auth/proof {"nonce"}` -> HMAC-SHA256(key, "gs-dot/server-proof/v1:" +
// nonce). The request carries no Authorization header and no key material. An
// impostor on the port cannot answer: it does not hold the key, replaying an old
// answer fails because the nonce is new, and the domain prefix means the answer
// can never be replayed as a client credential.
//
// Residual risk (documented in README.md): a network relay that forwards the
// proof to a real daemon and its answers back is indistinguishable from that
// daemon. Only a direct local/Docker URL avoids it.

const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const PROOF_PATH = '/auth/proof';
const PROOF_PREFIX = 'gs-dot/server-proof/v1:';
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

/** HMAC-SHA256 the daemon must answer for this nonce (domain separated). */
function proofHmac(token, nonce) {
  return crypto
    .createHmac('sha256', Buffer.from(token, 'utf8'))
    .update(Buffer.from(`${PROOF_PREFIX}${nonce}`, 'utf8'))
    .digest('hex');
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
 * Sends no key material: the server proves possession first, never the shell.
 * Never throws: returns `{ok, reason, ms, nonce?, status?}`.
 */
async function verifyDaemon({ baseUrl, token, nonce = freshNonce(), timeoutMs = DEFAULT_TIMEOUT_MS, fetchImpl = fetch }) {
  const started = process.hrtime.bigint();
  if (!token) return { ok: false, reason: 'no hay clave de acceso para verificar', ms: elapsedMs(started) };

  const url = new URL(PROOF_PATH, baseUrl).toString();
  let res;
  try {
    res = await fetchImpl(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ nonce }),
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch (err) {
    return { ok: false, reason: `proof failed: ${err.message}`, ms: elapsedMs(started), nonce };
  }
  if (!res.ok) {
    return { ok: false, reason: `proof refused (HTTP ${res.status})`, ms: elapsedMs(started), status: res.status, nonce };
  }
  const body = await res.json().catch(() => null);
  const answer = body && typeof body.proof === 'string' ? body.proof : '';
  const expected = proofHmac(token, nonce);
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

/** Remove the access key from any text (URLs, error messages) before it is logged or shown. */
function redactToken(text) {
  return String(text ?? '').replace(/#token=[^\s'"<>]*/g, '#token=…');
}

module.exports = {
  redactToken,
  PROOF_PATH,
  PROOF_PREFIX,
  defaultConfigDir,
  defaultTokenFile,
  expandHome,
  freshNonce,
  proofHmac,
  readToken,
  sameOrigin,
  verifyDaemon,
};
