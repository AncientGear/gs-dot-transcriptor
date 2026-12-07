#!/bin/sh
# Start the daemon in portable (Docker) mode.
#
# No host credentials are copied or mounted: the engine home lives inside the
# gs-dot-home volume and its sign-ins are created from the dot's «Cuentas» view
# (Pi's ModelRuntime writes the same auth.json the RPC engine reads). The access
# key and the daemon settings live in the bind-mounted config dir, which the
# host launcher creates with 0700.
set -eu

ENGINE_HOME="${GS_DOT_ENGINE_HOME:-${HOME}/.gentle-shell/agent}"
CONFIG_DIR="${GS_DOT_CONFIG_DIR:-${XDG_CONFIG_HOME:-${HOME}/.config}/gs-dot}"

# The engine home holds auth.json and the downloaded models: private, like Pi's own.
mkdir -p "$ENGINE_HOME"
chmod 700 "${HOME}/.gentle-shell" "$ENGINE_HOME" 2>/dev/null || true

# The daemon creates the key and settings here (0700 / 0600). It is a host bind
# mount: if the host user and the container user differ, say how to fix it
# instead of failing later with an opaque permission error.
mkdir -p "$CONFIG_DIR"
if [ ! -w "$CONFIG_DIR" ]; then
	echo "gs-dot: error: no puedo escribir ${CONFIG_DIR} como uid $(id -u)." >&2
	echo "gs-dot: creálo con tu usuario y modo 0700: scripts/gs-dot.sh docker up lo hace." >&2
	echo "gs-dot: si tu uid no es el del contenedor, compilá con GS_DOT_UID=\$(id -u) docker compose build." >&2
	exit 1
fi

if [ ! -s "${ENGINE_HOME}/auth.json" ]; then
	echo "gs-dot: sin cuentas del motor todavía: firmá desde ⚙ → Cuentas dentro del dot (API key)." >&2
fi

exec python -m app.main
