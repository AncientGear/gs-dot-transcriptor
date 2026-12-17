'use strict';

// The panel's ⌄ button minimizes to the dock instead of hiding it for good:
// a minimized panel shows up in the taskbar/dock so one click brings it back,
// and it leaves the dock again once it is restored.

const assert = require('node:assert/strict');
const { test } = require('node:test');

const { minimizeToDock, revealWindow, isShown, onRestored } = require('../lib/window');

function fakeWindow({ visible = true, minimized = false } = {}) {
  const calls = [];
  return {
    calls,
    skip: true,
    visible,
    minimized,
    isDestroyed: () => false,
    isVisible() { return this.visible; },
    isMinimized() { return this.minimized; },
    setSkipTaskbar(value) { calls.push(['setSkipTaskbar', value]); this.skip = value; },
    minimize() { calls.push(['minimize']); this.minimized = true; },
    restore() { calls.push(['restore']); this.minimized = false; },
    show() { calls.push(['show']); this.visible = true; },
    moveTop() { calls.push(['moveTop']); },
    focus() { calls.push(['focus']); },
  };
}

test('minimizing to the dock puts the panel in the taskbar, then minimizes it', () => {
  const win = fakeWindow();
  minimizeToDock(win);
  assert.deepEqual(win.calls, [['setSkipTaskbar', false], ['minimize']]);
  assert.equal(win.skip, false);
  assert.equal(win.minimized, true);
  assert.equal(isShown(win), false);
});

test('revealing a minimized panel restores it and takes it out of the dock', () => {
  const win = fakeWindow({ minimized: true });
  win.skip = false;
  revealWindow(win);
  assert.deepEqual(win.calls, [['restore'], ['setSkipTaskbar', true], ['show'], ['moveTop'], ['focus']]);
  assert.equal(win.skip, true);
  assert.equal(isShown(win), true);
});

test('revealing a hidden (not minimized) panel keeps the old show path', () => {
  const win = fakeWindow({ visible: false });
  revealWindow(win);
  assert.deepEqual(win.calls, [['setSkipTaskbar', true], ['show'], ['moveTop'], ['focus']]);
});

test('a panel restored from the dock by the window manager leaves the dock', () => {
  const win = fakeWindow({ minimized: false });
  win.skip = false;
  onRestored(win);
  assert.deepEqual(win.calls, [['setSkipTaskbar', true]]);
});

test('a visible, not minimized panel counts as shown; hidden or minimized does not', () => {
  assert.equal(isShown(fakeWindow()), true);
  assert.equal(isShown(fakeWindow({ visible: false })), false);
  assert.equal(isShown(fakeWindow({ minimized: true })), false);
  assert.equal(isShown(null), false);
});
