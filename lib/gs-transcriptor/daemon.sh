# shellcheck shell=sh
# Daemon mode (S4, S6, T2): venv, env file, systemd user unit / launchd agent.

DAEMON_VENV="$GS_TRANSCRIPTOR_HOME/venv"
DAEMON_ENV_FILE="$GS_TRANSCRIPTOR_CONFIG_DIR/daemon.env"
DAEMON_RUN_DIR="$GS_TRANSCRIPTOR_HOME/run"
DAEMON_PID_FILE="$DAEMON_RUN_DIR/daemon.pid"
DAEMON_LOG_DIR="$GS_TRANSCRIPTOR_HOME/logs"
DAEMON_LOG_FILE="$DAEMON_LOG_DIR/daemon.log"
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
	fi
	printf 'GS_DOT_CONFIG_DIR=%s\n' "$GS_TRANSCRIPTOR_DAEMON_CONFIG_DIR"
}

daemon_write_env() {
	daemon_env_gpu=$1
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

daemon_xml_escape() {
	printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g' -e "s/'/\&apos;/g" -e 's/"/\&quot;/g'
}

daemon_write_unit() {
	if ! mkdir -p "$DAEMON_UNIT_DIR"; then
		printf 'gs-transcriptor: error: no pude crear %s\n' "$DAEMON_UNIT_DIR" >&2
		exit 1
	fi
	daemon_tmp="$DAEMON_UNIT_FILE.tmp.$$"
	if ! {
		printf '[Unit]\n'
		printf 'Description=gs-transcriptor transcription daemon\n'
		printf 'After=network.target\n\n'
		printf '[Service]\n'
		printf 'Type=simple\n'
		printf 'WorkingDirectory=%s\n' "$(daemon_systemd_path "$GS_TRANSCRIPTOR_APP_DIR/backend")"
		printf 'EnvironmentFile=%s\n' "$(daemon_systemd_path "$DAEMON_ENV_FILE")"
		printf 'ExecStart="%s" -m app.main\n' "$(daemon_systemd_quoted "$DAEMON_VENV/bin/python")"
		printf 'Restart=on-failure\n'
		printf 'RestartSec=5\n\n'
		printf '[Install]\n'
		printf 'WantedBy=default.target\n'
	} >"$daemon_tmp"; then
		rm -f "$daemon_tmp"
		printf 'gs-transcriptor: error: no pude escribir %s\n' "$DAEMON_UNIT_FILE" >&2
		exit 1
	fi
	chmod 644 "$daemon_tmp" 2>/dev/null || true
	if ! mv "$daemon_tmp" "$DAEMON_UNIT_FILE"; then
		rm -f "$daemon_tmp"
		printf 'gs-transcriptor: error: no pude escribir %s\n' "$DAEMON_UNIT_FILE" >&2
		exit 1
	fi
}

daemon_write_plist() {
	daemon_plist_gpu=$1
	if ! mkdir -p "$DAEMON_PLIST_DIR" "$DAEMON_LOG_DIR"; then
		printf 'gs-transcriptor: error: no pude crear %s o %s\n' "$DAEMON_PLIST_DIR" "$DAEMON_LOG_DIR" >&2
		exit 1
	fi
	daemon_tmp="$DAEMON_PLIST_FILE.tmp.$$"
	if ! {
		printf '<?xml version="1.0" encoding="UTF-8"?>\n'
		printf '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
		printf '<plist version="1.0">\n<dict>\n'
		printf '  <key>Label</key>\n  <string>%s</string>\n' "$DAEMON_LABEL"
		printf '  <key>ProgramArguments</key>\n  <array>\n'
		printf '    <string>%s</string>\n' "$(daemon_xml_escape "$DAEMON_VENV/bin/python")"
		printf '    <string>-m</string>\n'
		printf '    <string>app.main</string>\n'
		printf '  </array>\n'
		printf '  <key>WorkingDirectory</key>\n  <string>%s</string>\n' "$(daemon_xml_escape "$GS_TRANSCRIPTOR_APP_DIR/backend")"
		printf '  <key>EnvironmentVariables</key>\n  <dict>\n'
		daemon_env_pairs "$daemon_plist_gpu" | while IFS= read -r daemon_line; do
			daemon_key=${daemon_line%%=*}
			daemon_val=${daemon_line#*=}
			printf '    <key>%s</key>\n    <string>%s</string>\n' "$daemon_key" "$(daemon_xml_escape "$daemon_val")"
		done
		printf '  </dict>\n'
		printf '  <key>StandardOutPath</key>\n  <string>%s</string>\n' "$(daemon_xml_escape "$DAEMON_LOG_FILE")"
		printf '  <key>StandardErrorPath</key>\n  <string>%s</string>\n' "$(daemon_xml_escape "$DAEMON_LOG_FILE")"
		printf '  <key>RunAtLoad</key>\n  <true/>\n'
		printf '  <key>KeepAlive</key>\n  <dict>\n    <key>SuccessfulExit</key>\n    <false/>\n  </dict>\n'
		printf '</dict>\n</plist>\n'
	} >"$daemon_tmp"; then
		rm -f "$daemon_tmp"
		printf 'gs-transcriptor: error: no pude escribir %s\n' "$DAEMON_PLIST_FILE" >&2
		exit 1
	fi
	chmod 644 "$daemon_tmp" 2>/dev/null || true
	if ! mv "$daemon_tmp" "$DAEMON_PLIST_FILE"; then
		rm -f "$daemon_tmp"
		printf 'gs-transcriptor: error: no pude escribir %s\n' "$DAEMON_PLIST_FILE" >&2
		exit 1
	fi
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

daemon_start_nohup() {
	if ! mkdir -p "$DAEMON_RUN_DIR" "$DAEMON_LOG_DIR"; then
		printf 'gs-transcriptor: error: no pude crear %s o %s\n' "$DAEMON_RUN_DIR" "$DAEMON_LOG_DIR" >&2
		exit 1
	fi
	chmod 700 "$DAEMON_RUN_DIR" 2>/dev/null || true
	if [ -f "$DAEMON_PID_FILE" ]; then
		daemon_oldpid=$(cat "$DAEMON_PID_FILE" 2>/dev/null || true)
		case "$daemon_oldpid" in
			''|*[!0-9]*) rm -f "$DAEMON_PID_FILE" ;;
			*) daemon_stop_pid >/dev/null 2>&1 || true ;;
		esac
	fi
	(
		set -a
		# shellcheck disable=SC1090
		. "$DAEMON_ENV_FILE"
		set +a
		cd "$GS_TRANSCRIPTOR_APP_DIR/backend" || exit 1
		exec nohup "$DAEMON_VENV/bin/python" -m app.main >>"$DAEMON_LOG_FILE" 2>&1 </dev/null
	) &
	daemon_pid=$!
	if ! printf '%s\n' "$daemon_pid" >"$DAEMON_PID_FILE"; then
		printf 'gs-transcriptor: error: no pude escribir %s\n' "$DAEMON_PID_FILE" >&2
		exit 1
	fi
	printf 'gs-transcriptor: daemon iniciado en segundo plano (pid %s)\n' "$daemon_pid"
	return 0
}

daemon_wait_health() {
	daemon_url="http://127.0.0.1:${PORT:-4318}/health"
	daemon_timeout="${GS_TRANSCRIPTOR_HEALTH_TIMEOUT:-120}"
	printf 'gs-transcriptor: esperando al daemon en %s (la primera vez descarga Whisper)\n' "$daemon_url"
	daemon_try=0
	while [ "$daemon_try" -lt "$daemon_timeout" ]; do
		if curl -fs -o /dev/null --max-time 2 "$daemon_url" >/dev/null 2>&1; then
			return 0
		fi
		daemon_try=$((daemon_try + 1))
		sleep 1
	done
	printf 'gs-transcriptor: error: el daemon no respondió en %s después de %s s; mirá gs-transcriptor logs\n' "$daemon_url" "$daemon_timeout" >&2
	return 1
}

daemon_show_ui() {
	daemon_ui_port="${PORT:-4318}"
	daemon_token_file="$GS_TRANSCRIPTOR_DAEMON_CONFIG_DIR/token"
	if [ -t 1 ] && [ -r "$daemon_token_file" ]; then
		daemon_key=$(cat "$daemon_token_file")
		printf 'gs-transcriptor: abrí http://127.0.0.1:%s/#token=%s\n' "$daemon_ui_port" "$daemon_key"
	else
		printf 'gs-transcriptor: abrí http://127.0.0.1:%s/ (la clave está en %s)\n' "$daemon_ui_port" "$daemon_token_file"
	fi
}

daemon_start() {
	daemon_require_python
	if ! command -v curl >/dev/null 2>&1; then
		printf 'gs-transcriptor: error: falta curl para esperar a que el daemon responda\n' >&2
		exit 1
	fi
	daemon_gpu_cfg=$(daemon_gpu_state)
	if [ "${GPU:-auto}" = "on" ] && [ "$daemon_gpu_cfg" != "on" ]; then
		printf 'gs-transcriptor: aviso: GPU no disponible en %s; Whisper usa CPU\n' "$(uname -s)" >&2
	fi
	daemon_ensure_venv "$daemon_gpu_cfg"
	daemon_write_env "$daemon_gpu_cfg"
	daemon_os=$(uname -s)
	case "$daemon_os" in
		Linux)
			if daemon_systemd_available; then
				daemon_write_unit
				if ! systemctl --user daemon-reload; then
					printf 'gs-transcriptor: error: systemctl --user daemon-reload falló\n' >&2
					exit 1
				fi
				if ! systemctl --user enable "$DAEMON_SERVICE"; then
					printf 'gs-transcriptor: error: no pude habilitar %s con systemctl --user\n' "$DAEMON_SERVICE" >&2
					exit 1
				fi
				if ! systemctl --user restart "$DAEMON_SERVICE"; then
					printf 'gs-transcriptor: error: no pude reiniciar %s con systemctl --user\n' "$DAEMON_SERVICE" >&2
					exit 1
				fi
				printf 'gs-transcriptor: servicio systemd de usuario activo (%s)\n' "$DAEMON_SERVICE"
			else
				daemon_start_nohup
			fi
			;;
		Darwin)
			daemon_write_plist "$daemon_gpu_cfg"
			launchctl bootout "gui/$(daemon_uid)/$DAEMON_LABEL" >/dev/null 2>&1 || true
			if ! launchctl bootstrap "gui/$(daemon_uid)" "$DAEMON_PLIST_FILE"; then
				printf 'gs-transcriptor: error: launchctl bootstrap falló para %s\n' "$DAEMON_LABEL" >&2
				exit 1
			fi
			printf 'gs-transcriptor: agente launchd activo (%s)\n' "$DAEMON_LABEL"
			;;
		*)
			printf 'gs-transcriptor: error: sistema operativo no soportado para el daemon: %s\n' "$daemon_os" >&2
			exit 1
			;;
	esac
	if ! daemon_wait_health; then
		exit 1
	fi
	daemon_show_ui
}

daemon_pid_state() {
	daemon_state_pid=""
	if [ -f "$DAEMON_PID_FILE" ]; then
		daemon_state_pid=$(cat "$DAEMON_PID_FILE" 2>/dev/null || true)
	fi
	case "$daemon_state_pid" in
		''|*[!0-9]*) printf 'detenido' ;;
		*)
			if daemon_pid_matches "$daemon_state_pid"; then
				printf 'activo (pid %s)' "$daemon_state_pid"
			else
				printf 'detenido'
			fi
			;;
	esac
}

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
		printf 'gs-transcriptor: daemon detenido (pid %s)\n' "$daemon_stop_val"
		return 0
	fi
	rm -f "$DAEMON_PID_FILE"
	return 1
}

daemon_stop() {
	daemon_os=$(uname -s)
	daemon_was_stopped=0
	case "$daemon_os" in
		Linux)
			if [ -f "$DAEMON_UNIT_FILE" ] && daemon_systemd_available; then
				if ! systemctl --user stop "$DAEMON_SERVICE" >/dev/null 2>&1; then
					printf 'gs-transcriptor: error: no pude detener %s con systemctl --user\n' "$DAEMON_SERVICE" >&2
					exit 1
				fi
				printf 'gs-transcriptor: daemon detenido (systemd usuario)\n'
				daemon_was_stopped=1
			fi
			;;
		Darwin)
			if [ -f "$DAEMON_PLIST_FILE" ] && command -v launchctl >/dev/null 2>&1; then
				launchctl bootout "gui/$(daemon_uid)/$DAEMON_LABEL" >/dev/null 2>&1 || true
				printf 'gs-transcriptor: daemon detenido (launchd)\n'
				daemon_was_stopped=1
			fi
			;;
	esac
	if daemon_stop_pid; then
		daemon_was_stopped=1
	fi
	if [ "$daemon_was_stopped" -eq 0 ]; then
		printf 'gs-transcriptor: el daemon ya estaba detenido\n'
	fi
	return 0
}

daemon_status() {
	daemon_os=$(uname -s)
	daemon_status_gpu=$(daemon_gpu_state)
	daemon_status_port="${PORT:-4318}"
	daemon_url="http://127.0.0.1:${daemon_status_port}/health"
	if curl -fs -o /dev/null --max-time 2 "$daemon_url" >/dev/null 2>&1; then
		daemon_health="ok"
	else
		daemon_health="sin respuesta"
	fi
	printf 'gs-transcriptor: modo: daemon\n'
	printf 'gs-transcriptor: puerto: %s\n' "$daemon_status_port"
	if [ "$daemon_status_gpu" = "on" ]; then
		printf 'gs-transcriptor: gpu: on (CUDA)\n'
	else
		printf 'gs-transcriptor: gpu: off (CPU)\n'
	fi
	case "$daemon_os" in
		Linux)
			if [ -f "$DAEMON_UNIT_FILE" ] && daemon_systemd_available; then
				daemon_svc_state=$(systemctl --user is-active "$DAEMON_SERVICE" 2>/dev/null || true)
				[ -n "$daemon_svc_state" ] || daemon_svc_state="desconocido"
				printf 'gs-transcriptor: servicio: %s (systemd usuario)\n' "$daemon_svc_state"
			else
				printf 'gs-transcriptor: servicio: %s\n' "$(daemon_pid_state)"
			fi
			;;
		Darwin)
			if [ -f "$DAEMON_PLIST_FILE" ] && command -v launchctl >/dev/null 2>&1 && launchctl print "gui/$(daemon_uid)/$DAEMON_LABEL" >/dev/null 2>&1; then
				printf 'gs-transcriptor: servicio: activo (launchd)\n'
			else
				printf 'gs-transcriptor: servicio: detenido\n'
			fi
			;;
		*)
			printf 'gs-transcriptor: servicio: desconocido (%s)\n' "$daemon_os"
			;;
	esac
	printf 'gs-transcriptor: health: %s (%s)\n' "$daemon_health" "$daemon_url"
	return 0
}

daemon_logs() {
	daemon_os=$(uname -s)
	if [ "$daemon_os" = "Linux" ] && [ -f "$DAEMON_UNIT_FILE" ] && daemon_systemd_available; then
		exec journalctl --user -u "$DAEMON_SERVICE" -f
	fi
	if [ ! -f "$DAEMON_LOG_FILE" ]; then
		printf 'gs-transcriptor: todavía no hay logs en %s\n' "$DAEMON_LOG_FILE" >&2
		exit 1
	fi
	exec tail -n 100 -f "$DAEMON_LOG_FILE"
}

# systemd unit values: `%` starts a specifier everywhere; inside a double-quoted
# ExecStart word `\` and `"` must be escaped too (a path with spaces stays one word).
daemon_systemd_path() {
	printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/ /\\x20/g' -e 's/%/%%/g'
}
daemon_systemd_quoted() {
	printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' -e 's/%/%%/g'
}

# Called by bin/gs-transcriptor uninstall (once the CLI dispatches it) to stop the daemon and
# remove only the service unit/plist it installed.
daemon_remove() {
	daemon_remove_os=$(uname -s)
	if ! ( daemon_stop ) >/dev/null 2>&1; then
		printf 'gs-transcriptor: error: no pude detener el daemon; se conservan el servicio y sus archivos\n' >&2
		return 1
	fi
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
			rm -f "$DAEMON_PID_FILE" 2>/dev/null || true
			;;
		Darwin)
			if [ -f "$DAEMON_PLIST_FILE" ]; then
				if command -v launchctl >/dev/null 2>&1; then
					launchctl bootout "gui/$(daemon_uid)/$DAEMON_LABEL" >/dev/null 2>&1 || true
				fi
				rm -f "$DAEMON_PLIST_FILE"
			fi
			rm -f "$DAEMON_PID_FILE" 2>/dev/null || true
			;;
	esac
	# Everything the daemon mode created under GS_TRANSCRIPTOR_HOME (app/ is the CLI's).
	rm -rf "$DAEMON_VENV" "$DAEMON_RUN_DIR" "$DAEMON_LOG_DIR"
	return 0
}
