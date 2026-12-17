'use strict';

// Panel visibility. The panel is a skip-taskbar overlay: hidden, it only comes
// back through the global shortcut or the tray. The panel's own ⌄ button
// minimizes it to the dock instead, so it can always be found again with one
// click; once restored it leaves the dock again (it is an overlay, not a window
// to switch to).

function alive(win) {
  return Boolean(win && !win.isDestroyed());
}

/** Visible on screen: shown and not minimized. */
function isShown(win) {
  return alive(win) && win.isVisible() && !win.isMinimized();
}

function minimizeToDock(win) {
  if (!alive(win)) return;
  win.setSkipTaskbar(false);
  win.minimize();
}

function revealWindow(win) {
  if (!alive(win)) return;
  if (win.isMinimized()) win.restore();
  win.setSkipTaskbar(true);
  win.show();
  win.moveTop();
  win.focus();
}

/** The window manager restored it (a click on its dock icon). */
function onRestored(win) {
  if (!alive(win)) return;
  win.setSkipTaskbar(true);
}

module.exports = { isShown, minimizeToDock, onRestored, revealWindow };
