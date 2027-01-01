'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const css = fs.readFileSync(path.join(__dirname, '..', '..', 'web', 'styles.css'), 'utf8');

function region(selector) {
  for (const [, selectors, body] of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const names = selectors.replace(/\/\*[\s\S]*?\*\//g, '').split(',').map((name) => name.trim());
    const match = names.includes(selector) && body.match(/-webkit-app-region:\s*([\w-]+)/);
    if (match) return match[1];
  }
  return null;
}

// Electron ignores z-index for drag regions: the header under the settings view
// swallows its clicks unless the view opts out.
test('the settings view opts out of the header drag region it covers', () => {
  assert.equal(region('body.shell .panel-head'), 'drag');
  assert.equal(region('body.shell .settings'), 'no-drag');
});

test('the settings header still moves the window, except on its buttons', () => {
  assert.equal(region('body.shell .settings-head'), 'drag');
  assert.equal(region('body.shell .settings-head button'), 'no-drag');
});
