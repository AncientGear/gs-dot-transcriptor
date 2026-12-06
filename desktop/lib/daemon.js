'use strict';

// Host daemon lifecycle: attach to a daemon that is already answering on the
// configured port, or spawn `<repo>/.venv/bin/python -m app.main` ourselves and
// wait until /health answers. We only ever kill a daemon we spawned.

const { spawn } = require('node:child_process');
const { once } = require('node:events');
const fs = require('node:fs');
const path = require('node:path');

const HEALTH_TIMEOUT_MS = 60_000;
const HEALTH_POLL_MS = 500;
const PROBE_TIMEOUT_MS = 1_000;
const STOP_GRACE_MS = 5_000;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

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
    if (await probeHealth(this.baseUrl)) {
      this.mode = 'attached';
      return this;
    }
    this._spawn();
    await this._waitForHealth();
    this.mode = 'spawned';
    return this;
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
      if (this.child && this.child.exitCode !== null) {
        throw new Error(
          `El daemon terminó (código ${this.child.exitCode}) antes de responder en ${this.baseUrl}/health.\n` +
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
