'use strict';

// System/output audio on Linux.
//
// What does NOT work here (verified on Ubuntu 24.04, GNOME, X11, PipeWire 1.0.5,
// Electron 45 / Chromium 156):
//   * `setDisplayMediaRequestHandler(..., { audio: 'loopback' })`: Electron only
//     implements loopback audio on Windows (Streams.audio is documented as
//     "currently only supported on Windows"), and getDisplayMedia returns a
//     video-only stream on Linux.
//   * PipeWire/PulseAudio monitor sources are not listed by this Chromium build
//     in navigator.mediaDevices.enumerateDevices(), so there is no monitor device
//     to pick either.
//
// What works: a PipeWire virtual *source* that mirrors the default sink monitor,
// created with `pw-loopback` (the same idea as PulseAudio's module-loopback).
// Chromium lists it as an ordinary audio input, so the web UI can capture the
// system output with plain getUserMedia({audio: {deviceId: ...}}).
//
// The node only exists while the shell runs and disappears with it; the default
// input device is left untouched.

const { spawn, spawnSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const SOURCE_NAME = 'gs-dot-system-audio';
const SOURCE_LABEL = 'GS Dot system audio';
const SYNC_TIMEOUT_MS = 3_000; // PipeWire CLIs must never hang the main process
const START_TIMEOUT_MS = 6_000;
const POLL_MS = 400;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function hasCommand(command) {
  const dirs = (process.env.PATH || '').split(path.delimiter).filter(Boolean);
  return dirs.some((dir) => {
    try {
      return fs.existsSync(path.join(dir, command));
    } catch {
      return false;
    }
  });
}

function defaultSinkName() {
  const inspect = spawnSync('wpctl', ['inspect', '@DEFAULT_AUDIO_SINK@'], { encoding: 'utf8', timeout: SYNC_TIMEOUT_MS });
  if (inspect.status === 0 && inspect.stdout) {
    const match = inspect.stdout.match(/node\.name = "([^"]+)"/);
    if (match) return match[1];
  }
  const dump = spawnSync('pw-dump', [], { encoding: 'utf8', maxBuffer: 64 * 1024 * 1024, timeout: SYNC_TIMEOUT_MS });
  if (dump.status === 0 && dump.stdout) {
    try {
      for (const entry of JSON.parse(dump.stdout)) {
        const props = (entry && entry.info && entry.info.props) || {};
        if (props['media.class'] === 'Audio/Sink' && props['node.name']) return props['node.name'];
      }
    } catch {
      /* ignore malformed dump */
    }
  }
  return null;
}

function sourceExists() {
  const dump = spawnSync('pw-dump', [], { encoding: 'utf8', maxBuffer: 64 * 1024 * 1024, timeout: SYNC_TIMEOUT_MS });
  if (dump.status !== 0 || !dump.stdout) return false;
  // pw-loopback names the source device `output.<name>` and its capture stream
  // `input.<name>`; only the `Audio/Source` node is a capture device.
  const accepts = (name) => name === SOURCE_NAME || name === `output.${SOURCE_NAME}`;
  try {
    return JSON.parse(dump.stdout).some((entry) => {
      const props = (entry && entry.info && entry.info.props) || {};
      return props['media.class'] === 'Audio/Source' && accepts(String(props['node.name'] || ''));
    });
  } catch {
    return false;
  }
}

class SystemAudioBridge {
  constructor({ log }) {
    this.log = log;
    this.child = null;
    this.sinkName = null;
    this.started = false;
    this.stopping = false;
    this.reason = null;
  }

  /** Whether this platform can be given a system-audio source at all. */
  checkSupport() {
    if (process.platform !== 'linux') return { supported: false, reason: `plataforma ${process.platform}` };
    if (process.env.GS_DOT_NO_SYSTEM_AUDIO === '1') return { supported: false, reason: 'GS_DOT_NO_SYSTEM_AUDIO=1' };
    if (!hasCommand('pw-loopback')) return { supported: false, reason: 'falta pw-loopback (PipeWire)' };
    if (!hasCommand('pw-dump')) return { supported: false, reason: 'falta pw-dump (PipeWire)' };
    const pipewire = spawnSync('pw-cli', ['info', '0'], { encoding: 'utf8', timeout: SYNC_TIMEOUT_MS });
    if (pipewire.status !== 0) return { supported: false, reason: 'PipeWire no responde' };
    return { supported: true, reason: null };
  }

  /** Create the virtual source and wait until PipeWire (and Chromium) can see it. */
  async start() {
    const support = this.checkSupport();
    if (!support.supported) {
      this.reason = support.reason;
      this.log(`audio del sistema no disponible: ${support.reason}`);
      return false;
    }

    this.sinkName = defaultSinkName();
    if (!this.sinkName) {
      this.reason = 'no encontré el sink de audio por defecto';
      this.log(`audio del sistema no disponible: ${this.reason}`);
      return false;
    }

    // -C targets the sink; stream.capture.sink makes the capture side read the
    // sink's monitor; the playback side becomes a real Audio/Source device.
    // stdin stays piped: pw-loopback exits immediately when its stdin is closed.
    this.child = spawn(
      'pw-loopback',
      [
        '-n', SOURCE_NAME,
        '-m', '[FL, FR]',
        '-C', this.sinkName,
        '--capture-props', 'stream.capture.sink=true',
        '--playback-props', `media.class=Audio/Source node.description="${SOURCE_LABEL}"`,
      ],
      { stdio: ['pipe', 'pipe', 'pipe'] },
    );
    this.child.stdout.setEncoding('utf8');
    this.child.stderr.setEncoding('utf8');
    this.child.stderr.on('data', (chunk) => {
      const line = String(chunk).trim();
      if (line) this.log(`pw-loopback: ${line}`);
    });
    this.child.on('exit', (code, signal) => {
      if (!this.stopping) this.log(`pw-loopback terminó (code ${code}, signal ${signal})`);
    });
    // Without a listener a failed spawn would crash the main process; degrade to mic-only instead.
    this.child.on('error', (err) => {
      this.spawnError = err;
      this.log(`pw-loopback no arrancó: ${err.message}; sigo sólo con micrófono`);
    });

    const deadline = Date.now() + START_TIMEOUT_MS;
    while (Date.now() < deadline) {
      if (sourceExists()) {
        this.started = true;
        this.log(`audio del sistema disponible como "${SOURCE_LABEL}" (sink ${this.sinkName})`);
        return true;
      }
      if (this.child.exitCode !== null || this.spawnError) break;
      await sleep(POLL_MS);
    }

    this.reason = 'la fuente virtual no apareció en PipeWire';
    this.log(`audio del sistema no disponible: ${this.reason}`);
    this.stop();
    return false;
  }

  stop() {
    this.stopping = true;
    if (this.child && this.child.exitCode === null) {
      try {
        this.child.kill('SIGTERM');
      } catch {
        /* already gone */
      }
    }
    this.child = null;
    this.started = false;
  }

  describe() {
    return {
      supported: this.checkSupport().supported,
      started: this.started,
      reason: this.reason,
      nodeName: SOURCE_NAME,
      deviceLabel: SOURCE_LABEL,
      sink: this.sinkName,
    };
  }
}

module.exports = { SystemAudioBridge, SOURCE_NAME, SOURCE_LABEL };
