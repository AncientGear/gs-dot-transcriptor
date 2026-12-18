'use strict';

// System-audio capture policy for the desktop shell (S3).
//
// Electron 45's `setDisplayMediaRequestHandler` grants `audio: 'loopback'`
// where Chromium implements it:
//   * win32: supported for years; unchanged.
//   * darwin: loopback uses ScreenCaptureKit on macOS 13+ and, on macOS 14.2+,
//     Chromium's default CoreAudio Tap path (NSAudioCaptureUsageDescription
//     Info.plist key + "System Audio Recording" TCC permission). macOS 12.7.6
//     and older cannot capture desktop audio without a kernel extension.
//   * linux: no loopback from Electron; lib/system-audio.js publishes a
//     PipeWire virtual source instead (unchanged).
//
// macOS 15+ uses the native system picker (`useSystemPicker: true`, which
// skips the JS display-media handler and triggers the TCC prompt); macOS 13-14
// keeps the custom handler with loopback and the verified origin + fresh key
// proof gate in main.js. Linux uses a PipeWire virtual source instead. Pure
// functions so the per-platform decisions are testable without Electron.

const MACOS_MIN_SYSTEM_AUDIO = '13.0';
const MACOS_CORE_AUDIO_TAP = '14.2';
const MACOS_SYSTEM_PICKER = '15.0';

function parseVersion(value) {
  if (typeof value !== 'string') return null;
  const match = value.trim().match(/^(\d+)(?:[._](\d+))?(?:[._](\d+))?/);
  if (!match) return null;
  return [Number(match[1]), Number(match[2] || 0), Number(match[3] || 0)];
}

function compareVersions(a, b) {
  for (let index = 0; index < Math.max(a.length, b.length); index += 1) {
    const diff = (a[index] || 0) - (b[index] || 0);
    if (diff) return diff < 0 ? -1 : 1;
  }
  return 0;
}

function isMacVersionAtLeast(version, minimum) {
  const parsed = parseVersion(version);
  const min = parseVersion(minimum);
  if (!parsed || !min) return null;
  return compareVersions(parsed, min) >= 0;
}

function macosSystemAudioSupport(version) {
  const trimmed = typeof version === 'string' ? version.trim() : '';
  const supported = isMacVersionAtLeast(trimmed, MACOS_MIN_SYSTEM_AUDIO);
  let reason = null;
  if (supported === null) {
    reason = `versión de macOS desconocida; el audio del sistema necesita macOS ${MACOS_MIN_SYSTEM_AUDIO} o posterior`;
  } else if (!supported) {
    reason = `macOS ${trimmed} es anterior a macOS ${MACOS_MIN_SYSTEM_AUDIO}`;
  }
  return {
    version: trimmed,
    supported: supported === true,
    minVersion: MACOS_MIN_SYSTEM_AUDIO,
    coreAudioTap: isMacVersionAtLeast(trimmed, MACOS_CORE_AUDIO_TAP) === true,
    tapMinVersion: MACOS_CORE_AUDIO_TAP,
    reason,
  };
}

/**
 * Decide whether the display-media handler may grant audio loopback.
 * @param {string} platform process.platform
 * @param {string} version macOS version (process.getSystemVersion()), ignored elsewhere
 * @param {{forceLoopback?: boolean}} [options] GS_DOT_LOOPBACK=1
 */
function displayMediaPolicy(platform, version = '', { forceLoopback = false } = {}) {
  if (platform === 'win32') {
    return {
      platform,
      loopback: true,
      audio: 'loopback',
      pipewire: false,
      useSystemPicker: false,
      reason: null,
      macos: null,
    };
  }
  if (platform === 'darwin') {
    const macos = macosSystemAudioSupport(version);
    // macOS 15+ handles display + system audio in the native picker; the custom
    // handler is not invoked, so loopback is only offered on macOS 13-14 --
    // unless GS_DOT_LOOPBACK=1 forces the custom handler, as on every platform.
    const useSystemPicker =
      forceLoopback !== true && macos.supported && isMacVersionAtLeast(version, MACOS_SYSTEM_PICKER) === true;
    const loopback = !useSystemPicker && (macos.supported || forceLoopback === true);
    return {
      platform,
      loopback,
      audio: loopback ? 'loopback' : null,
      pipewire: false,
      useSystemPicker,
      reason: useSystemPicker || loopback ? null : macos.reason,
      macos,
    };
  }
  if (platform === 'linux') {
    const loopback = forceLoopback === true;
    return {
      platform,
      loopback,
      audio: loopback ? 'loopback' : null,
      pipewire: true,
      useSystemPicker: false,
      reason: loopback ? null : 'Linux usa la fuente virtual de PipeWire',
      macos: null,
    };
  }
  return {
    platform,
    loopback: forceLoopback === true,
    audio: forceLoopback === true ? 'loopback' : null,
    pipewire: false,
    useSystemPicker: false,
    reason: forceLoopback === true ? null : `plataforma ${platform} sin loopback`,
    macos: null,
  };
}

/** Audio value the display-media handler grants for one request, or null. */
function displayAudioForRequest(policy, audioRequested) {
  return policy.loopback && audioRequested ? policy.audio : null;
}

module.exports = {
  MACOS_CORE_AUDIO_TAP,
  MACOS_MIN_SYSTEM_AUDIO,
  compareVersions,
  displayAudioForRequest,
  displayMediaPolicy,
  isMacVersionAtLeast,
  macosSystemAudioSupport,
  parseVersion,
};
