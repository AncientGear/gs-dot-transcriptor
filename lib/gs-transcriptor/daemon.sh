# shellcheck shell=sh
# Daemon mode (S4, S6, S2): venv, requirements hash, daemon.env, and cleanup
# of a v0.2.0 systemd/launchd service left behind. The app itself spawns the
# daemon from the venv and stops it when it quits (GS_DOT_PYTHON).

DAEMON_VENV="$GS_TRANSCRIPTOR_HOME/venv"
DAEMON_ENV_FILE="$GS_TRANSCRIPTOR_CONFIG_DIR/daemon.env"
DAEMON_RUN_DIR="$GS_TRANSCRIPTOR_HOME/run"
DAEMON_PID_FILE="$DAEMON_RUN_DIR/daemon.pid"
DAEMON_LOG_DIR="$GS_TRANSCRIPTOR_HOME/logs"
DAEMON_UNIT_DIR="$HOME/.config/systemd/user"
DAEMON_UNIT_FILE="$DAEMON_UNIT_DIR/gs-transcriptor.service"
DAEMON_PLIST_DIR="$HOME/Library/LaunchAgents"
DAEMON_PLIST_FILE="$DAEMON_PLIST_DIR/com.ancientgear.gs-transcriptor.plist"
DAEMON_LABEL="com.ancientgear.gs-transcriptor"
DAEMON_SERVICE="gs-transcriptor.service"

daemon_sha256() {
	if command -v sha256sum >/dev/null 2>&1; then
		sha256sum | cut -d' ' -f1
	elif command -v shasum >/dev/null 2>&1; then
		shasum -a 256 | cut -d' ' -f1
	else
		cksum | awk '{print $1 "-" $2}'
	fi
}

daemon_require_python() {
	if ! command -v python3 >/dev/null 2>&1; then
		printf 'gs-transcriptor: error: falta python3 (necesitás Python 3.10 o superior)\n' >&2
		exit 1
	fi
	if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
		printf 'gs-transcriptor: error: necesitás Python 3.10 o superior (actualizá python3)\n' >&2
		exit 1
	fi
}

# Resolved GPU mode: "on" only on Linux (S6: macOS is always CPU).
daemon_gpu_state() {
	case "${GPU:-auto}" in
		on)
			if [ "$(uname -s)" = "Linux" ]; then
				printf 'on'
			else
				printf 'off'
			fi
			;;
		off)
			printf 'off'
			;;
		auto)
			if [ "$(uname -s)" = "Linux" ] && gs_transcriptor_has_nvidia; then
				printf 'on'
			else
				printf 'off'
			fi
			;;
		*)
			printf 'off'
			;;
	esac
}

daemon_ensure_venv() {
	daemon_venv_gpu=$1
	if [ ! -f "$GS_TRANSCRIPTOR_APP_DIR/backend/requirements.txt" ]; then
		printf 'gs-transcriptor: error: falta %s; reinstalá con install.sh\n' "$GS_TRANSCRIPTOR_APP_DIR/backend/requirements.txt" >&2
		exit 1
	fi
	if [ ! -x "$DAEMON_VENV/bin/python" ]; then
		if ! mkdir -p "$GS_TRANSCRIPTOR_HOME"; then
			printf 'gs-transcriptor: error: no pude crear %s\n' "$GS_TRANSCRIPTOR_HOME" >&2
			exit 1
		fi
		printf 'gs-transcriptor: creando el venv en %s\n' "$DAEMON_VENV"
		if ! python3 -m venv "$DAEMON_VENV"; then
			printf 'gs-transcriptor: error: no pude crear el venv en %s\n' "$DAEMON_VENV" >&2
			exit 1
		fi
	fi
	daemon_reqs="$GS_TRANSCRIPTOR_APP_DIR/backend/requirements.txt"
	daemon_reqgpu="$GS_TRANSCRIPTOR_APP_DIR/backend/requirements-gpu.txt"
	if [ "$daemon_venv_gpu" = "on" ] && [ ! -f "$daemon_reqgpu" ]; then
		printf 'gs-transcriptor: error: falta %s\n' "$daemon_reqgpu" >&2
		exit 1
	fi
	daemon_want=$(
		{
			printf 'gpu=%s\n' "$daemon_venv_gpu"
			cat "$daemon_reqs"
			if [ "$daemon_venv_gpu" = "on" ]; then
				cat "$daemon_reqgpu"
			fi
		} | daemon_sha256
	)
	daemon_stamp="$DAEMON_VENV/.gs-transcriptor-deps"
	daemon_have=$(cat "$daemon_stamp" 2>/dev/null || true)
	if [ "$daemon_have" != "$daemon_want" ]; then
		if [ "$daemon_venv_gpu" = "on" ]; then
			printf 'gs-transcriptor: instalando dependencias de Python (requirements.txt, requirements-gpu.txt)\n'
		else
			printf 'gs-transcriptor: instalando dependencias de Python (requirements.txt)\n'
		fi
		if ! "$DAEMON_VENV/bin/pip" install -q --upgrade pip; then
			printf 'gs-transcriptor: error: no pude actualizar pip en %s\n' "$DAEMON_VENV" >&2
			exit 1
		fi
		if ! "$DAEMON_VENV/bin/pip" install -q -r "$daemon_reqs"; then
			printf 'gs-transcriptor: error: no pude instalar %s\n' "$daemon_reqs" >&2
			exit 1
		fi
		if [ "$daemon_venv_gpu" = "on" ]; then
			if ! "$DAEMON_VENV/bin/pip" install -q -r "$daemon_reqgpu"; then
				printf 'gs-transcriptor: error: no pude instalar %s\n' "$daemon_reqgpu" >&2
				exit 1
			fi
		fi
		if ! printf '%s\n' "$daemon_want" >"$daemon_stamp"; then
			printf 'gs-transcriptor: error: no pude escribir %s\n' "$daemon_stamp" >&2
			exit 1
		fi
	fi
}

# KEY=VALUE pairs the daemon reads (backend/app/config.py and store.config_dir).
# SOURCE_LANG/TARGET_LANG have no backend environment variable: session.py defaults
# to target=es and source=auto, and the web UI sends the chosen pair.
daemon_env_pairs() {
	daemon_pairs_gpu=$1
	printf 'GS_DOT_HOST=127.0.0.1\n'
	printf 'GS_DOT_PORT=%s\n' "${PORT:-4318}"
	printf 'WHISPER_MODEL=%s\n' "${WHISPER_MODEL:-base}"
	if [ "$daemon_pairs_gpu" = "on" ]; then
		printf 'WHISPER_DEVICE=cuda\n'
	else
		printf 'WHISPER_DEVICE=cpu\n'
	fi
	if [ "${ENGINE:-none}" = "none" ]; then
		printf 'TRANSLATOR=none\n'
	else
		printf 'TRANSLATOR_CMD=%s\n' "$ENGINE"
		if gs_transcriptor_is_local_engine "$ENGINE"; then
			printf 'GS_DOT_ENGINE_HOME=%s\n' "$GS_TRANSCRIPTOR_ENGINE_HOME"
			printf 'GS_DOT_PI_SDK=%s\n' "$GS_TRANSCRIPTOR_ENGINE_SDK"
		fi
	fi
	printf 'GS_DOT_CONFIG_DIR=%s\n' "$GS_TRANSCRIPTOR_DAEMON_CONFIG_DIR"
}

daemon_write_env() {
	daemon_env_gpu=$1
	if gs_transcriptor_is_local_engine "${ENGINE:-}"; then
		gs_transcriptor_ensure_engine_home || exit 1
	fi
	if ! mkdir -p "$GS_TRANSCRIPTOR_CONFIG_DIR"; then
		printf 'gs-transcriptor: error: no pude crear %s\n' "$GS_TRANSCRIPTOR_CONFIG_DIR" >&2
		exit 1
	fi
	chmod 700 "$GS_TRANSCRIPTOR_CONFIG_DIR" 2>/dev/null || true
	daemon_tmp="$DAEMON_ENV_FILE.tmp.$$"
	if ! (
		umask 077
		daemon_env_pairs "$daemon_env_gpu" | while IFS= read -r daemon_line; do
			daemon_key=${daemon_line%%=*}
			daemon_val=${daemon_line#*=}
			printf '%s=%s\n' "$daemon_key" "$(gs_transcriptor_quote "$daemon_val")"
		done
	) >"$daemon_tmp"; then
		rm -f "$daemon_tmp"
		printf 'gs-transcriptor: error: no pude escribir %s\n' "$DAEMON_ENV_FILE" >&2
		exit 1
	fi
	if ! chmod 600 "$daemon_tmp"; then
		rm -f "$daemon_tmp"
		printf 'gs-transcriptor: error: no pude fijar permisos de %s\n' "$DAEMON_ENV_FILE" >&2
		exit 1
	fi
	if ! mv "$daemon_tmp" "$DAEMON_ENV_FILE"; then
		rm -f "$daemon_tmp"
		printf 'gs-transcriptor: error: no pude escribir %s\n' "$DAEMON_ENV_FILE" >&2
		exit 1
	fi
	chmod 600 "$DAEMON_ENV_FILE" 2>/dev/null || true
}

daemon_systemd_available() {
	command -v systemctl >/dev/null 2>&1 || return 1
	systemctl --user show-environment >/dev/null 2>&1
}

daemon_uid() {
	id -u 2>/dev/null || printf '0'
}

# True only when the pid is alive and its command line is our daemon (not a reused PID).
daemon_pid_matches() {
	case "$1" in ''|*[!0-9]*) return 1 ;; esac
	case "$(ps -p "$1" -o args= 2>/dev/null || true)" in
		*"$DAEMON_VENV/bin/python"*app.main*) return 0 ;;
	esac
	return 1
}

# Stop a daemon left by v0.2.0's nohup fallback; never signals a stale unrelated pid.
daemon_stop_pid() {
	[ -f "$DAEMON_PID_FILE" ] || return 1
	daemon_stop_val=$(cat "$DAEMON_PID_FILE" 2>/dev/null || true)
	case "$daemon_stop_val" in
		''|*[!0-9]*)
			rm -f "$DAEMON_PID_FILE"
			return 1
			;;
	esac
	if daemon_pid_matches "$daemon_stop_val"; then
		kill "$daemon_stop_val" 2>/dev/null || true
		daemon_wait=0
		while [ "$daemon_wait" -lt 50 ] && kill -0 "$daemon_stop_val" 2>/dev/null; do
			sleep 0.1
			daemon_wait=$((daemon_wait + 1))
		done
		if kill -0 "$daemon_stop_val" 2>/dev/null; then
			kill -9 "$daemon_stop_val" 2>/dev/null || true
		fi
		rm -f "$DAEMON_PID_FILE"
		return 0
	fi
	rm -f "$DAEMON_PID_FILE"
	return 1
}

# Called by bin/gs-transcriptor --uninstall: stop/remove a service unit or plist
# left by v0.2.0, then remove the venv and runtime dirs created by daemon mode.
daemon_remove() {
	daemon_retire_legacy || return 1
	rm -f "$DAEMON_PID_FILE" 2>/dev/null || true
	rm -rf "$DAEMON_VENV" "$DAEMON_RUN_DIR" "$DAEMON_LOG_DIR"
	return 0
}

# Stop and remove a v0.2.0 systemd unit / launchd agent / nohup daemon. Also run
# on every launch: an upgrade without --uninstall leaves the old service holding
# the port with a daemon whose app dir was replaced. Keeps the venv.
daemon_retire_legacy() {
	if [ ! -f "$DAEMON_UNIT_FILE" ] && [ ! -f "$DAEMON_PLIST_FILE" ] && [ ! -f "$DAEMON_PID_FILE" ]; then
		return 0
	fi
	daemon_legacy_found=1
	daemon_remove_os=$(uname -s)
	case "$daemon_remove_os" in
		Linux)
			if [ -f "$DAEMON_UNIT_FILE" ]; then
				if ! daemon_systemd_available || ! systemctl --user disable --now "$DAEMON_SERVICE" >/dev/null 2>&1; then
					printf 'gs-transcriptor: error: no pude deshabilitar %s; se conservan el servicio y sus archivos\n' "$DAEMON_SERVICE" >&2
					return 1
				fi
				rm -f "$DAEMON_UNIT_FILE"
				systemctl --user daemon-reload >/dev/null 2>&1 || true
			fi
			;;
		Darwin)
			if [ -f "$DAEMON_PLIST_FILE" ]; then
				if command -v launchctl >/dev/null 2>&1; then
					launchctl bootout "gui/$(daemon_uid)/$DAEMON_LABEL" >/dev/null 2>&1 || true
				fi
				rm -f "$DAEMON_PLIST_FILE"
			fi
			;;
	esac
	daemon_stop_pid >/dev/null 2>&1 || true
	rm -f "$DAEMON_PID_FILE" 2>/dev/null || true
	if [ "$daemon_legacy_found" = 1 ] && [ "${1:-}" = notify ]; then
		printf 'gs-transcriptor: detuve y quité el servicio de la v0.2.0 (ahora la app arranca y detiene el daemon)\n' >&2
	fi
	return 0
}
