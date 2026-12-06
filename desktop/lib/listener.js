'use strict';

// Who is listening on 127.0.0.1:<port>? (Linux, via /proc.) The shell grants
// microphone/screen permissions to the daemon origin, so it must not trust
// whatever process happened to bind the port first.

const fs = require('node:fs');

const LISTEN = '0A';

/** Inode of the LISTEN socket bound to loopback (or any address) on `port`. */
function listeningInode(port) {
  const hexPort = port.toString(16).toUpperCase().padStart(4, '0');
  for (const table of ['/proc/net/tcp', '/proc/net/tcp6']) {
    let text;
    try { text = fs.readFileSync(table, 'utf8'); } catch { continue; }
    for (const line of text.split('\n').slice(1)) {
      const cols = line.trim().split(/\s+/);
      if (cols.length < 10 || cols[3] !== LISTEN) continue;
      if (cols[1].split(':')[1] === hexPort) return cols[9];
    }
  }
  return null;
}

/** PID owning that socket, among processes we may inspect (our own uid). */
function listenerPid(port) {
  const inode = listeningInode(port);
  if (!inode) return null;
  const target = `socket:[${inode}]`;
  for (const pid of fs.readdirSync('/proc').filter((d) => /^\d+$/.test(d))) {
    let fds;
    try { fds = fs.readdirSync(`/proc/${pid}/fd`); } catch { continue; } // other users: unreadable
    for (const fd of fds) {
      try {
        if (fs.readlinkSync(`/proc/${pid}/fd/${fd}`) === target) return Number(pid);
      } catch { /* fd closed meanwhile */ }
    }
  }
  return null;
}

/** uid, cwd and argv of a process we own, or null. */
function describe(pid) {
  try {
    const status = fs.readFileSync(`/proc/${pid}/status`, 'utf8');
    const uid = Number(/^Uid:\s+(\d+)/m.exec(status)[1]);
    const cwd = fs.readlinkSync(`/proc/${pid}/cwd`);
    const argv = fs.readFileSync(`/proc/${pid}/cmdline`, 'utf8').split('\0').filter(Boolean);
    return { uid, cwd, argv };
  } catch {
    return null;
  }
}

module.exports = { listenerPid, describe };
