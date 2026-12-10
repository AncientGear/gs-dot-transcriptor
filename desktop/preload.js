'use strict';

// Preload: the only bridge between the daemon web UI and the desktop shell.
// Contract documented in desktop/README.md.

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('gsDot', {
  /** 'linux' | 'darwin' | 'win32' — lets the web UI adapt (e.g. system audio). */
  platform: process.platform,
  /** Hide the overlay; it can be re-opened with the global shortcut or the tray. */
  hide: () => ipcRenderer.send('gs-dot:hide'),
  /** Quit the desktop shell (and the daemon, if the shell spawned it). */
  quit: () => ipcRenderer.send('gs-dot:quit'),
  /** The panel lost its access key: ask the shell to re-verify the daemon and reload it with the key. */
  requestKey: () => ipcRenderer.send('gs-dot:request-key'),
});
