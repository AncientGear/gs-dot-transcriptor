'use strict';

// System-audio capture policy per platform (S3): macOS grants Electron's
// display-media loopback from macOS 13 (ScreenCaptureKit; CoreAudio Tap on
// 14.2+), Windows keeps its loopback, and Linux keeps the PipeWire bridge
// with no display-media audio.

const assert = require('node:assert/strict');
const { test } = require('node:test');

const {
  MACOS_CORE_AUDIO_TAP,
  MACOS_MIN_SYSTEM_AUDIO,
  displayAudioForRequest,
  displayMediaPolicy,
  macosSystemAudioSupport,
} = require('../lib/display-media');

test('Windows keeps display-media loopback audio as before', () => {
  const policy = displayMediaPolicy('win32', '');
  assert.equal(policy.loopback, true);
  assert.equal(policy.audio, 'loopback');
  assert.equal(policy.pipewire, false);
  assert.equal(policy.useSystemPicker, false);
  assert.equal(displayAudioForRequest(policy, true), 'loopback');
  assert.equal(displayAudioForRequest(policy, false), null);
});

test('Linux keeps the PipeWire bridge and grants no display-media audio', () => {
  const policy = displayMediaPolicy('linux', '');
  assert.equal(policy.loopback, false);
  assert.equal(policy.audio, null);
  assert.equal(policy.pipewire, true);
  assert.equal(policy.useSystemPicker, false);
  assert.equal(displayAudioForRequest(policy, true), null);

  // GS_DOT_LOOPBACK=1 remains the explicit escape hatch it was before.
  const forced = displayMediaPolicy('linux', '', { forceLoopback: true });
  assert.equal(forced.loopback, true);
  assert.equal(forced.audio, 'loopback');
  assert.equal(displayAudioForRequest(forced, true), 'loopback');
});

test('macOS 13 and 14 use the custom handler with display-media loopback audio', () => {
  for (const version of ['13.0', '13.6.1', '14.1.2', '14.2', '14.9']) {
    const policy = displayMediaPolicy('darwin', version);
    assert.equal(policy.loopback, true, version);
    assert.equal(policy.audio, 'loopback', version);
    assert.equal(policy.pipewire, false, version);
    assert.equal(policy.useSystemPicker, false, version);
    assert.equal(policy.reason, null, version);
    assert.equal(displayAudioForRequest(policy, true), 'loopback', version);
    assert.equal(displayAudioForRequest(policy, false), null, version);
  }
});

test('macOS 15 and later use the native system picker instead of the custom handler', () => {
  for (const version of ['15.0', '15.7.0', '26.5.2']) {
    const policy = displayMediaPolicy('darwin', version);
    assert.equal(policy.useSystemPicker, true, version);
    assert.equal(policy.loopback, false, version);
    assert.equal(policy.audio, null, version);
    assert.equal(policy.pipewire, false, version);
    assert.equal(policy.reason, null, version);
    assert.equal(displayAudioForRequest(policy, true), null, version);
  }
});

test('macOS 14.2 and later use the CoreAudio Tap permission path', () => {
  assert.equal(MACOS_MIN_SYSTEM_AUDIO, '13.0');
  assert.equal(MACOS_CORE_AUDIO_TAP, '14.2');

  const tap = macosSystemAudioSupport('14.2.1');
  assert.equal(tap.supported, true);
  assert.equal(tap.coreAudioTap, true);
  assert.equal(tap.minVersion, '13.0');
  assert.equal(tap.tapMinVersion, '14.2');

  const sck = macosSystemAudioSupport('13.6.1');
  assert.equal(sck.supported, true);
  assert.equal(sck.coreAudioTap, false);
});

test('macOS older than 13 gets no loopback promise and names the minimum', () => {
  const policy = displayMediaPolicy('darwin', '12.7.6');
  assert.equal(policy.loopback, false);
  assert.equal(policy.audio, null);
  assert.equal(policy.pipewire, false);
  assert.equal(displayAudioForRequest(policy, true), null);
  assert.match(policy.reason, /macOS 12\.7\.6/);
  assert.match(policy.reason, /13\.0/);

  const unknown = displayMediaPolicy('darwin', '');
  assert.equal(unknown.loopback, false);
  assert.match(unknown.reason, /macOS/);
});

test('GS_DOT_LOOPBACK=1 still forces loopback on macOS', () => {
  const forced = displayMediaPolicy('darwin', '12.7.6', { forceLoopback: true });
  assert.equal(forced.loopback, true);
  assert.equal(forced.audio, 'loopback');
  assert.equal(displayAudioForRequest(forced, true), 'loopback');
});

test('other platforms stay without loopback unless forced', () => {
  const policy = displayMediaPolicy('freebsd', '');
  assert.equal(policy.loopback, false);
  assert.equal(policy.pipewire, false);
  assert.equal(displayAudioForRequest(policy, true), null);
});

test('GS_DOT_LOOPBACK=1 on macOS 15+ keeps the custom handler with loopback', () => {
  const forced = displayMediaPolicy('darwin', '15.2', { forceLoopback: true });
  assert.equal(forced.useSystemPicker, false);
  assert.equal(forced.loopback, true);
  assert.equal(forced.audio, 'loopback');
});
