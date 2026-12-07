'use strict';

// Host daemon lifecycle: attach to a daemon that is already listening on the
// configured port (or at a configured URL, e.g. published from Docker), or spawn
// `<repo>/.venv/bin/python -m app.main` ourselves and wait until /health answers.
// We only ever kill a daemon we spawned.
//
// The port is trusted for microphone/screen only after the daemon proves it
// holds the access key (lib/auth.js); the /proc owner check stays as an extra
// local-only defence when the listener is visible there.

const { spawn } = require('node:child_process');
const { once } = require('node:events');
const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');
const { listenerPid, describe, isRepoDaemon, startingDaemonPids } = require('./listener');
const { verifyDaemon } = require('./auth');

const HEALTH_TIMEOUT_MS = 60_000;
const HEALTH_POLL_MS = 500;
const PROBE_TIMEOUT_MS = 1_000;
const STOP_GRACE_MS = 5_000;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** True when something accepts TCP connections on the port (even if /health is not ready yet). */
function portInUse(port, timeoutMs = PROBE_TIMEOUT_MS) {
  return new Promise((resolve) => {
    const socket = net.connect({ host: '127.0.0.1', port });
    const done = (inUse) => { socket.destroy(); resolve(inUse); };
    socket.setTimeout(timeoutMs, () => done(true)); // accepted the SYN but silent: still occupied
    socket.once('connect', () => done(true));
    socket.once('error', (err) => done(err.code !== 'ECONNREFUSED'));
  });
}

/** True when the daemon answers `GET /health` with `{ok: true}`. */
async function probeHealth(baseUrl, timeoutMs = PROBE_TIMEOUT_MS) {
  try {
    const res = await fetch(`${baseUrl}/health`, { signal: AbortSignal.timeout(timeoutMs) });
    if (!res.ok) return false;
    const body = await res.json().catch(() => null);
    return body !== null && body.ok !== false;
  } catch {
    return false;
  }
}

class Daemon {
  /**
   * @param {{ repoRoot: string, port: number, userDataDir: string,
   *           baseUrl?: string, allowSpawn?: boolean }} options
   *
   * `baseUrl` is for a daemon we do not own (for example one published from a
   * Docker container); with it the shell never spawns a daemon of its own,
   * because the key it reads would be that other daemon's.
   */
  constructor({ repoRoot, port, userDataDir, baseUrl, allowSpawn = true }) {
    this.repoRoot = repoRoot;
    this.userDataDir = userDataDir;
    // No trailing slash: the panel URL appends `/?shell=desktop`.
    const rawBase = (baseUrl || `http://127.0.0.1:${port}`).trim();
    this.baseUrl = rawBase.replace(/\/+$/, '') || `http://127.0.0.1:${port}`;
    const parsed = new URL(this.baseUrl);
    this.port = Number(parsed.port || 80);
    this.loopback = ['127.0.0.1', 'localhost', '[::1]', '::1'].includes(parsed.hostname);
    this.allowSpawn = allowSpawn && !baseUrl;
    this.logFile = path.join(userDataDir, 'logs', 'daemon.log');
    this.child = null;
    this.mode = null; // 'attached' | 'spawned'
    this.exit = null; // { code, signal } once a spawned daemon exits
    this.trusted = false; // proof of key possession, refreshed by verifyKey()
    this.lastVerify = null;
    this.localDefence = null;
    this._logStream = null;
    this._stopping = false;
  }

  /** Interpreter of the host venv, overridable with GS_DOT_PYTHON. */
  get pythonPath() {
    return process.env.GS_DOT_PYTHON || path.join(this.repoRoot, '.venv', 'bin', 'python');
  }

  get backendDir() {
    return path.join(this.repoRoot, 'backend');
  }

  async start() {
    if (!this.allowSpawn) {
      // A configured daemon (possibly another machine/container): attach only.
      if (!(await probeHealth(this.baseUrl))) {
        throw new Error(
          `No hay un daemon de GS Dot en ${this.baseUrl}/health.\n` +
            'Arrancalo (o revisa GS_DOT_URL / daemonUrl en settings.json) y volve a abrir la app.',
        );
      }
      this.mode = 'attached';
      this.localDefence = this._localDefence();
      return this;
    }
    const starting = process.platform === 'linux'
      && startingDaemonPids(fs.realpathSync(this.backendDir), this.port).length > 0;
    if (starting || (await portInUse(this.port))) {
      // Our daemon may still be starting (bound or not): wait for it, never spawn a second one.
      await this._waitForHealth();
      this.mode = 'attached';
      this.localDefence = this._localDefence();
      return this;
    }
    this._spawn();
    this.mode = 'spawned'; // before waiting: a startup timeout must still stop the child
    await this._waitForHealth();
    this.localDefence = this._localDefence();
    return this;
  }

  /**
   * Prove the port belongs to a daemon that holds our key (S2). The result of
   * the last proof is what the synchronous permission checks consult; every
   * real grant calls this again with a fresh nonce.
   */
  async verifyKey(token) {
    const proof = await verifyDaemon({ baseUrl: this.baseUrl, token });
    this.localDefence = this._localDefence();
    this.trusted = proof.ok && this.localDefence.ok !== false;
    // `ok` is the combined answer every caller must use: the key proof AND the
    // local /proc defence (when it can see the listener). `proofOk` keeps the raw proof.
    const reason = this.trusted || !proof.ok
      ? proof.reason
      : `el proceso que escucha no es el daemon de GS Dot (${this.localDefence.detail || 'defensa local'})`;
    this.lastVerify = { ...proof, proofOk: proof.ok, ok: this.trusted, reason, local: this.localDefence };
    if (process.env.GS_DOT_DEBUG) {
      this._log(`verify: ok=${this.trusted} ms=${proof.ms.toFixed(2)} local=${JSON.stringify(this.localDefence)}`);
    }
    return this.lastVerify;
  }

  /**
   * Cached answer: the last key proof plus the local /proc check. Used by the
   * synchronous permission handlers; never the only gate for a grant.
   */
  isTrusted() {
    if (this.mode === null) return false;
    return this.trusted === true;
  }

  /**
   * Extra, local-only defence: when the listener is visible in /proc and belongs
   * to our user, it must be this repo's daemon (or our own child).
   *
   * A loopback listener that /proc cannot attribute (`ok: null`: another user, or
   * Docker's `docker-proxy` running as root) is deliberately allowed: the
   * authority is the cryptographic proof in lib/auth.js (the server proves it
   * holds the key before the shell sends it anything), not socket ownership. The
   * same goes for a non-loopback configured URL, where /proc cannot say anything
   * at all. Only a positive `ok: false` from /proc blocks trust.
   */
  _localDefence() {
    const expectedPid = this.mode === 'spawned' && this.child ? this.child.pid : null;
    if (!this.loopback) {
      return { ok: null, detail: `${this.baseUrl} no es loopback: sólo la clave decide` };
    }
    if (process.platform !== 'linux') {
      return expectedPid !== null
        ? { ok: true, detail: `hijo pid ${expectedPid}` }
        : { ok: null, detail: 'sin /proc en esta plataforma' };
    }
    let pid;
    try {
      pid = listenerPid(this.port);
    } catch (err) {
      return { ok: null, detail: `no pude leer /proc: ${err.message}` };
    }
    if (pid === null) return { ok: null, detail: 'el que escucha no se ve en /proc' };
    if (expectedPid !== null) {
      return pid === expectedPid
        ? { ok: true, detail: `pid ${pid} es el hijo de la app` }
        : { ok: false, detail: `pid ${pid} no es el hijo de la app (${expectedPid})` };
    }
    let info = null;
    try {
      info = describe(pid);
    } catch {
      info = null;
    }
    if (!info) return { ok: null, detail: `pid ${pid} no es inspeccionable (otro usuario o docker-proxy)` };
    if (info.uid !== process.getuid()) return { ok: null, detail: `pid ${pid} es del uid ${info.uid}` };
    let repo = false;
    try {
      repo = isRepoDaemon(info, fs.realpathSync(this.backendDir));
    } catch {
      repo = false;
    }
    return repo
      ? { ok: true, detail: `pid ${pid} es un daemon de este repo y de este usuario` }
      : { ok: false, detail: `pid ${pid} es otro proceso de este usuario` };
  }

  _spawn() {
    const python = this.pythonPath;
    const cwd = this.backendDir;
    if (!fs.existsSync(python)) {
      throw new Error(
        `No encuentro el intérprete del daemon en ${python}.\n\n` +
          'Crea el venv del repo:\n  python3 -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt\n' +
          'o define GS_DOT_PYTHON con la ruta a otro intérprete.',
      );
    }
    if (!fs.existsSync(path.join(cwd, 'app', 'main.py'))) {
      throw new Error(`No encuentro backend/app/main.py bajo ${cwd}.`);
    }

    fs.mkdirSync(path.dirname(this.logFile), { recursive: true });
    this._logStream = fs.createWriteStream(this.logFile, { flags: 'a' });
    this._log(`=== ${new Date().toISOString()} arrancando ${python} -m app.main `
      + `(cwd ${cwd}, GS_DOT_PORT=${this.port}) ===`);

    this.child = spawn(python, ['-m', 'app.main'], {
      cwd,
      env: { ...process.env, GS_DOT_PORT: String(this.port), PYTHONUNBUFFERED: '1' },
      stdio: ['ignore', 'pipe', 'pipe'],
    });

    this._pipe(this.child.stdout, 'out');
    this._pipe(this.child.stderr, 'err');

    this.child.on('exit', (code, signal) => {
      this.exit = { code, signal };
      this._log(`=== ${new Date().toISOString()} el daemon terminó (code ${code}, signal ${signal}) ===`);
    });
    this.child.on('error', (err) => {
      this.exit = this.exit || { code: null, signal: `spawn error: ${err && err.message}` };
      this._log(`=== error del proceso: ${err && err.message} ===`);
    });
  }

  /** Forward a child stream to the log file, keeping partial lines per stream. */
  _pipe(stream, tag) {
    if (!stream) return;
    stream.setEncoding('utf8');
    let rest = '';
    stream.on('data', (chunk) => {
      const lines = (rest + chunk).split(/\r?\n/);
      rest = lines.pop() ?? '';
      for (const line of lines) this._log(`[${tag}] ${line}`);
    });
    stream.on('end', () => {
      if (rest) this._log(`[${tag}] ${rest}`);
      rest = '';
    });
  }

  _log(line) {
    if (this._logStream) this._logStream.write(`${line}\n`);
  }

  _closeLog() {
    if (this._logStream) {
      this._logStream.end();
      this._logStream = null;
    }
  }

  async _waitForHealth() {
    const deadline = Date.now() + HEALTH_TIMEOUT_MS;
    while (Date.now() < deadline) {
      if (await probeHealth(this.baseUrl)) return;
      if (this.child && this.exit) {
        throw new Error(
          `El daemon terminó (código ${this.exit.code}, señal ${this.exit.signal}) antes de responder en ${this.baseUrl}/health.\n` +
            `Revisa el log: ${this.logFile}`,
        );
      }
      await sleep(HEALTH_POLL_MS);
    }
    throw new Error(
      `El daemon no respondió en ${this.baseUrl}/health tras ${HEALTH_TIMEOUT_MS / 1000} s.\n` +
        `Revisa el log: ${this.logFile}`,
    );
  }

  /** Stop the daemon only when we spawned it; attached daemons are left alone. */
  async stop() {
    if (this.mode !== 'spawned' || !this.child || this._stopping) {
      this._closeLog();
      return;
    }
    this._stopping = true;
    const child = this.child;
    if (child.exitCode === null && child.signalCode === null) {
      child.kill('SIGTERM');
      const exited = await Promise.race([once(child, 'exit').then(() => true), sleep(STOP_GRACE_MS).then(() => false)]);
      if (!exited) {
        child.kill('SIGKILL');
        await Promise.race([once(child, 'exit'), sleep(2_000)]);
      }
    }
    this._closeLog();
  }

  /** Last-resort synchronous kill, for process exit paths that cannot await. */
  killSync() {
    if (this.mode !== 'spawned' || !this.child) return;
    if (this.child.exitCode === null && this.child.signalCode === null) {
      try {
        this.child.kill('SIGTERM');
      } catch {
        /* already gone */
      }
    }
  }
}

module.exports = { Daemon, probeHealth };
