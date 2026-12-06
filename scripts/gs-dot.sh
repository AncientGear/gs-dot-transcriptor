#!/usr/bin/env bash
# Host launcher for GS Dot: prepares the Python venv and the Electron shell once,
# then opens the dot (Ctrl+Alt+Space toggles the panel).
#
#   scripts/gs-dot.sh            # set up if needed, then open the desktop app
#   scripts/gs-dot.sh setup      # only set up
#   scripts/gs-dot.sh daemon     # only run the daemon (browser at http://127.0.0.1:4318)
#
# The daemon and the Gentle Shell engine run as you, with your own Gentle Shell
# home, so every model you use in the terminal (claude-bridge included) works.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="$ROOT/.venv"
cmd="${1:-open}"

need() { command -v "$1" >/dev/null 2>&1 || { echo "gs-dot: falta '$1' ($2)" >&2; exit 1; }; }

# Python side only: enough for the daemon (browser mode, headless servers).
setup_python() {
	need python3 "Python 3.11+"
	command -v gentle-shell >/dev/null 2>&1 || echo "gs-dot: aviso: no encuentro gentle-shell en PATH; la traducción no va a andar" >&2

	if [ ! -x "$VENV/bin/python" ]; then
		echo "gs-dot: creando el venv en $VENV"
		python3 -m venv "$VENV"
	fi
	local stamp="$VENV/.gs-dot-deps"
	local reqs=("$ROOT/backend/requirements.txt")
	if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
		reqs+=("$ROOT/backend/requirements-gpu.txt") # CUDA libs from pip, no system CUDA needed
	fi
	local want
	want="$(cat "${reqs[@]}" | sha256sum | cut -d' ' -f1)"
	if [ "$(cat "$stamp" 2>/dev/null || true)" != "$want" ]; then
		echo "gs-dot: instalando dependencias de Python (${reqs[*]##*/})"
		"$VENV/bin/pip" install -q --upgrade pip
		for r in "${reqs[@]}"; do "$VENV/bin/pip" install -q -r "$r"; done
		echo "$want" >"$stamp"
	fi
}

# Electron shell, only needed to open the desktop app.
setup_desktop() {
	need node "Node 22+"
	need npm "viene con Node"
	if [ ! -d "$ROOT/desktop/node_modules/electron" ]; then
		echo "gs-dot: instalando la app de escritorio (Electron)"
		(cd "$ROOT/desktop" && npm install --no-fund --no-audit)
	fi
}

case "$cmd" in
	setup) setup_python && setup_desktop ;;
	daemon)
		setup_python
		cd "$ROOT/backend" && exec "$VENV/bin/python" -m app.main
		;;
	open)
		setup_python
		setup_desktop
		cd "$ROOT/desktop" && exec npm start
		;;
	*)
		echo "uso: $0 [open|setup|daemon]" >&2
		exit 2
		;;
esac
