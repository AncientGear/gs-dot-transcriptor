'use strict';

// Host daemon lifecycle: attach to a daemon that is already listening on the
// configured port, or spawn `<repo>/.venv/bin/python -m app.main` ourselves and
// wait until /health answers. We only ever kill a daemon we spawned.
//
// The page served on that port gets microphone/screen permissions, so before
// using it we verify who owns the listening socket (Linux): our own child, or
// an already-running gs-dot daemon of this user started from this repo.

const { spawn } = require('node:child_process');
const { once } = require('node:events');
const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');
const { listenerPid, describe, isRepoDaemon, startingDaemonPids } = require('./listener');

const TRUST_CACHE_MS = 1_000;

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
   * @param {{ repoRoot: string, port: number, userDataDir: string }} options
   */
  constructor({ repoRoot, port, userDataDir }) {
    this.repoRoot = repoRoot;
    this.port = port;
    this.userDataDir = userDataDir;
    this.baseUrl = `http://127.0.0.1:${port}`;
    this.logFile = path.join(userDataDir, 'logs', 'daemon.log');
    this.child = null;
    this.mode = null; // 'attached' | 'spawned'
    this.exit = null; // { code, signal } once a spawned daemon exits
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
    const starting = process.platform === 'linux'
      && startingDaemonPids(fs.realpathSync(this.backendDir), this.port).length > 0;
    if (starting || (await portInUse(this.port))) {
      // Our daemon may still be starting (bound or not): wait for it, never spawn a second one.
      await this._waitForHealth();
      this._verifyListener(null);
      this.mode = 'attached';
      return this;
    }
    this._spawn();
    this.mode = 'spawned'; // before waiting: a startup timeout must still stop the child
    await this._waitForHealth();
    this._verifyListener(this.child.pid);
    return this;
  }

  /**
   * Re-check, right now, that the port still belongs to the daemon we verified
   * (it could have exited and been replaced). Used before loading the page and
   * before every permission grant; cached briefly because /proc scans cost.
   */
  isTrusted() {
    if (this._trust && Date.now() - this._trust.at < TRUST_CACHE_MS) return this._trust.ok;
    let ok = false;
    try {
      this._verifyListener(this.mode === 'spawned' ? this.child.pid : null);
      ok = this.mode !== null;
    } catch {
      ok = false;
    }
    this._trust = { at: Date.now(), ok };
    return ok;
  }

  /** Refuse to use the port unless its listener is the expected gs-dot daemon. */
  _verifyListener(expectedPid) {
    if (process.platform !== 'linux') {
      if (expectedPid !== null) return; // our own child answered; no /proc to check further
      throw new Error(
        `Ya hay algo escuchando en ${this.baseUrl} y en esta plataforma no puedo verificar que sea ` +
          'el daemon de GS Dot. Ciérralo o usa otro GS_DOT_PORT.',
      );
    }
    const pid = listenerPid(this.port);
    let ok;
    if (expectedPid !== null) {
      ok = pid === expectedPid;
    } else {
      const info = pid ? describe(pid) : null;
      ok = isRepoDaemon(info, fs.realpathSync(this.backendDir));
    }
    if (!ok) {
      throw new Error(
        `El proceso que escucha en ${this.baseUrl} no es el daemon de GS Dot de este repo ` +
          `(pid ${pid ?? 'desconocido'}). No le doy acceso al micrófono ni a la pantalla.\n` +
          'Ciérralo (por ejemplo `docker compose down`) o usa otro GS_DOT_PORT.',
      );
    }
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
