#!/usr/bin/env bash
# Host launcher for GS Dot: prepares the Python venv and the Electron shell once,
# then opens the dot (Ctrl+Alt+Space toggles the panel).
#
#   scripts/gs-dot.sh            # set up if needed, then open the desktop app
#   scripts/gs-dot.sh setup      # only set up
#   scripts/gs-dot.sh daemon     # only run the daemon (browser at http://127.0.0.1:4318)
#
# Portable mode in Docker (S4), the container owns its engine home and sign-ins:
#
#   scripts/gs-dot.sh docker up [gpu]   # create ./data/config (0700), build, start, wait for /health
#   scripts/gs-dot.sh docker open [gpu] # make sure it is up and open the desktop app attached to it
#   scripts/gs-dot.sh docker logs       # follow the container logs (they never carry the key)
#   scripts/gs-dot.sh docker down       # stop it; the volume and ./data (key, settings) stay
#
# The host commands below run the daemon and the Gentle Shell engine as you, with
# your own Gentle Shell home, so every model you use in the terminal
# (claude-bridge included) works. Docker mode is the opposite: nothing of your
# host credentials is mounted, and you sign in from the dot's ⚙ → Cuentas view.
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

# ---------------------------------------------------------------- Docker (S4)

DATA_DIR="${GS_DOT_DATA_DIR:-$ROOT/data}"
DOCKER_PORT="${GS_DOT_PUBLISHED_PORT:-4318}"
CONFIG_DIR="$DATA_DIR/config"
TOKEN_FILE="$CONFIG_DIR/token"

docker_usage() {
	cat >&2 <<-EOF
		uso: $0 docker [up|open|logs|down] [gpu]

		  up [gpu]     crea $CONFIG_DIR (0700), compila y arranca; espera /health
		  open [gpu]   asegura que esté arriba y abre la app de escritorio conectada
		  logs         sigue los logs del contenedor (la clave nunca se escribe ahí)
		  down         detiene el contenedor; el volumen y $DATA_DIR se conservan

		Variables: GS_DOT_PUBLISHED_PORT (4318), GS_DOT_DATA_DIR ($ROOT/data), GS_DOT_UID ($(id -u)).
	EOF
}

# The daemon creates the access key and settings inside a host bind mount, so the
# directory has to exist, be yours and be 0700 *before* the container starts:
# Docker would otherwise create it as root (and the container runs as you).
prepare_docker() {
	need docker "Docker"
	docker compose version >/dev/null 2>&1 || {
		echo "gs-dot: falta Docker Compose v2 ('docker compose')" >&2
		exit 1
	}
	need curl "curl, para esperar /health"
	if [ "$(id -u)" -eq 0 ]; then
		echo "gs-dot: corré esto con tu usuario, no con root (el contenedor usa tu uid)" >&2
		exit 1
	fi
	export GS_DOT_UID="${GS_DOT_UID:-$(id -u)}"
	export GS_DOT_PUBLISHED_PORT="$DOCKER_PORT"
	export GS_DOT_DATA_DIR="$DATA_DIR"
	# The daemon's allowlist always has the container port (4318); the browser sees
	# the *published* one, so it has to be listed when they differ. Any origin the
	# user configured (a remote/HTTPS proxy) stays in the list.
	GS_DOT_ALLOWED_ORIGINS="${GS_DOT_ALLOWED_ORIGINS:-},http://127.0.0.1:${DOCKER_PORT},http://localhost:${DOCKER_PORT}"
	export GS_DOT_ALLOWED_ORIGINS="${GS_DOT_ALLOWED_ORIGINS#,}"
	mkdir -p "$CONFIG_DIR"
	if [ "$(stat -c %u "$CONFIG_DIR")" != "$(id -u)" ]; then
		echo "gs-dot: error: $CONFIG_DIR pertenece a otro usuario (uid $(stat -c %u "$CONFIG_DIR"));" >&2
		echo "gs-dot: la clave del daemon vive ahí, así que tiene que ser tuya. Ajustá el dueño o usá otro GS_DOT_DATA_DIR." >&2
		exit 1
	fi
	chmod 700 "$CONFIG_DIR"
}

compose() { (cd "$ROOT" && docker compose "$@"); }

# `gpu` selects the opt-in CUDA service; both publish the same port and share the
# volume, so only one of them runs.
compose_profile() {
	if [ "${1:-}" = gpu ]; then
		PROFILE=(--profile gpu)
		SERVICE=(gs-dot-gpu)
	else
		PROFILE=()
		SERVICE=(gs-dot)
	fi
}

wait_health() {
	local url="http://127.0.0.1:${DOCKER_PORT}/health" attempt
	for attempt in $(seq 1 90); do
		if curl -fs -o /dev/null --max-time 2 "$url"; then
			return 0
		fi
		sleep 2
	done
	echo "gs-dot: el daemon no respondió en $url; mirá '$0 docker logs'" >&2
	return 1
}

show_url() {
	# The key-bearing URL only goes to an interactive terminal, never to a pipe or file.
	if [ -r "$TOKEN_FILE" ] && [ -t 1 ]; then
		echo "gs-dot: abrí http://127.0.0.1:${DOCKER_PORT}/#token=$(cat "$TOKEN_FILE")"
	elif [ -r "$TOKEN_FILE" ]; then
		echo "gs-dot: abrí http://127.0.0.1:${DOCKER_PORT}/#token=<clave en $TOKEN_FILE>"
	else
		echo "gs-dot: la clave va a estar en $TOKEN_FILE cuando el daemon la cree"
	fi
}

docker_up() {
	compose_profile "${1:-}"
	compose ${PROFILE[@]+"${PROFILE[@]}"} up -d --build "${SERVICE[@]}"
	wait_health
	show_url
}

# Open the desktop app attached to the local container: one place, always after /health.
attach_desktop() {
	wait_health || exit 1
	setup_desktop
	cd "$ROOT/desktop"
	GS_DOT_URL="http://127.0.0.1:${DOCKER_PORT}" GS_DOT_TOKEN_FILE="$TOKEN_FILE" exec npm start
}

docker_open() {
	compose_profile "${1:-}"
	compose ${PROFILE[@]+"${PROFILE[@]}"} up -d "${SERVICE[@]}" # no rebuild: fast when it is already built
	attach_desktop
}

# Host `open` attaches to a running local container only when the user did not
# choose a daemon (GS_DOT_URL) and the Docker side can be prepared; otherwise it
# keeps the host path.
docker_attach_wanted() {
	[ -z "${GS_DOT_URL:-}" ] || return 1
	command -v docker >/dev/null 2>&1 || return 1
	compose ps --status running -q 2>/dev/null | grep -q . || return 1
	(prepare_docker) >/dev/null 2>&1
}

case "$cmd" in
	setup) setup_python && setup_desktop ;;
	daemon)
		setup_python
		cd "$ROOT/backend" && exec "$VENV/bin/python" -m app.main
		;;
	open)
		# The Docker daemon already running? Attach to it with its own key instead of
		# failing on the host key file (the container's key lives in $DATA_DIR/config).
		if docker_attach_wanted; then
			echo "gs-dot: el daemon de Docker ya está corriendo; me conecto a él (GS_DOT_URL elige otro daemon)"
			prepare_docker
			attach_desktop
		fi
		setup_python
		setup_desktop
		cd "$ROOT/desktop" && exec npm start
		;;
	docker)
		case "${2:-}" in
			up)
				prepare_docker
				docker_up "${3:-}"
				;;
			open)
				prepare_docker
				docker_open "${3:-}"
				;;
			logs)
				prepare_docker
				compose logs -f --tail 100
				;;
			down)
				prepare_docker
				compose down
				echo "gs-dot: detenido; el volumen gs-dot-home y $DATA_DIR (clave, ajustes) se conservan"
				;;
			*)
				docker_usage
				exit 2
				;;
		esac
		;;
	*)
		echo "uso: $0 [open|setup|daemon|docker]" >&2
		exit 2
		;;
esac
