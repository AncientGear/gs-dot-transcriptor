# shellcheck shell=sh
# Shared configuration and helpers for the gs-transcriptor CLI (T1, T5).

GS_TRANSCRIPTOR_VERSION="0.3.0"
GS_TRANSCRIPTOR_HOME="${GS_TRANSCRIPTOR_HOME:-$HOME/.local/share/gs-transcriptor}"
GS_TRANSCRIPTOR_APP_DIR="$GS_TRANSCRIPTOR_HOME/app"
GS_TRANSCRIPTOR_BIN_DIR="${GS_TRANSCRIPTOR_BIN_DIR:-$HOME/.local/bin}"
GS_TRANSCRIPTOR_CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/gs-transcriptor"
GS_TRANSCRIPTOR_INSTALL_ENV="$GS_TRANSCRIPTOR_CONFIG_DIR/install.env"
# The daemon keeps its own data (access key token, settings.json) in the
# unchanged gs-dot directory (S8).
GS_TRANSCRIPTOR_DAEMON_CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/gs-dot"
# Local Pi engine installed inside the app when gentle-shell is absent (S7).
GS_TRANSCRIPTOR_ENGINE_DIR="$GS_TRANSCRIPTOR_HOME/engine"
GS_TRANSCRIPTOR_ENGINE_HOME="$GS_TRANSCRIPTOR_ENGINE_DIR/home"
GS_TRANSCRIPTOR_ENGINE_PI="$GS_TRANSCRIPTOR_ENGINE_DIR/node_modules/.bin/pi"
GS_TRANSCRIPTOR_ENGINE_SDK="$GS_TRANSCRIPTOR_ENGINE_DIR/node_modules/@earendil-works/pi-coding-agent"

# The bundled Gentle Shell adds itself to PATH only in the shell profile, which a
# desktop menu launch never reads. Appended last, so a gentle-shell on PATH wins.
if ! command -v gentle-shell >/dev/null 2>&1 && [ -x "$HOME/.gentle-shell/bin/gentle-shell" ]; then
	PATH="$PATH:$HOME/.gentle-shell/bin"
	export PATH
fi

# Print a value safe to put in a KEY=VALUE shell file.
gs_transcriptor_quote() {
	case "$1" in
		*[!A-Za-z0-9_./:@%+,-]*|'')
			gs_quote_escaped=$(printf '%s' "$1" | sed "s/'/'\\\\''/g")
			printf "'%s'" "$gs_quote_escaped"
			;;
		*)
			printf '%s' "$1"
			;;
	esac
}

# Load install.env with defaults for anything missing. Returns 1 if not configured.
load_config() {
	[ -f "$GS_TRANSCRIPTOR_INSTALL_ENV" ] || return 1
	MODE=daemon
	GPU=auto
	PORT=4318
	SOURCE_LANG=auto
	TARGET_LANG=es
	ENGINE=none
	WHISPER_MODEL=base
	# shellcheck disable=SC1090
	. "$GS_TRANSCRIPTOR_INSTALL_ENV"
	return 0
}

print_config() {
	load_config || return 1
	printf 'MODE=%s\n' "$(gs_transcriptor_quote "$MODE")"
	printf 'GPU=%s\n' "$(gs_transcriptor_quote "$GPU")"
	printf 'PORT=%s\n' "$(gs_transcriptor_quote "$PORT")"
	printf 'SOURCE_LANG=%s\n' "$(gs_transcriptor_quote "$SOURCE_LANG")"
	printf 'TARGET_LANG=%s\n' "$(gs_transcriptor_quote "$TARGET_LANG")"
	printf 'ENGINE=%s\n' "$(gs_transcriptor_quote "$ENGINE")"
	printf 'WHISPER_MODEL=%s\n' "$(gs_transcriptor_quote "$WHISPER_MODEL")"
}

save_config() {
	umask 077
	mkdir -p "$GS_TRANSCRIPTOR_CONFIG_DIR" || return 1
	chmod 700 "$GS_TRANSCRIPTOR_CONFIG_DIR" || return 1
	gs_save_tmp="$GS_TRANSCRIPTOR_INSTALL_ENV.tmp.$$"
	if ! {
		printf 'MODE=%s\n' "$(gs_transcriptor_quote "$MODE")"
		printf 'GPU=%s\n' "$(gs_transcriptor_quote "$GPU")"
		printf 'PORT=%s\n' "$(gs_transcriptor_quote "$PORT")"
		printf 'SOURCE_LANG=%s\n' "$(gs_transcriptor_quote "$SOURCE_LANG")"
		printf 'TARGET_LANG=%s\n' "$(gs_transcriptor_quote "$TARGET_LANG")"
		printf 'ENGINE=%s\n' "$(gs_transcriptor_quote "$ENGINE")"
		printf 'WHISPER_MODEL=%s\n' "$(gs_transcriptor_quote "$WHISPER_MODEL")"
	} >"$gs_save_tmp"; then
		rm -f "$gs_save_tmp"
		return 1
	fi
	if ! chmod 600 "$gs_save_tmp"; then
		rm -f "$gs_save_tmp"
		return 1
	fi
	if ! mv "$gs_save_tmp" "$GS_TRANSCRIPTOR_INSTALL_ENV"; then
		rm -f "$gs_save_tmp"
		return 1
	fi
	chmod 600 "$GS_TRANSCRIPTOR_INSTALL_ENV" || return 1
	return 0
}

gs_transcriptor_has_nvidia() {
	command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1
}

gs_transcriptor_detect_engine() {
	if command -v gentle-shell >/dev/null 2>&1; then
		printf '%s' 'gentle-shell --'
	elif [ -x "$GS_TRANSCRIPTOR_ENGINE_PI" ]; then
		printf '%s' "$GS_TRANSCRIPTOR_ENGINE_PI"
	else
		printf '%s' 'none'
	fi
}

# True when the saved engine is the local Pi installed in the app (S7).
gs_transcriptor_is_local_engine() {
	[ "${1:-}" = "$GS_TRANSCRIPTOR_ENGINE_PI" ]
}

# Private engine home (accounts) for the local Pi; 0700 like the config dirs.
gs_transcriptor_ensure_engine_home() {
	if ! mkdir -p "$GS_TRANSCRIPTOR_ENGINE_HOME"; then
		printf 'gs-transcriptor: error: no pude crear %s\n' "$GS_TRANSCRIPTOR_ENGINE_HOME" >&2
		return 1
	fi
	if ! chmod 700 "$GS_TRANSCRIPTOR_ENGINE_HOME"; then
		printf 'gs-transcriptor: error: no pude fijar permisos de %s\n' "$GS_TRANSCRIPTOR_ENGINE_HOME" >&2
		return 1
	fi
	return 0
}

gs_transcriptor_docker_ready() {
	command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1
}

# Default mode (S7): gentle-shell on PATH -> daemon; else Docker running ->
# docker; else daemon with the local Pi.
gs_transcriptor_default_mode() {
	if command -v gentle-shell >/dev/null 2>&1; then
		printf '%s' 'daemon'
	elif gs_transcriptor_docker_ready; then
		printf '%s' 'docker'
	else
		printf '%s' 'daemon'
	fi
}

# One-line reason the wizard shows for its default mode.
gs_transcriptor_default_mode_note() {
	if [ "${1:-}" = 'docker' ]; then
		printf '%s' 'modo por defecto: docker (Docker está corriendo y gentle-shell no está en PATH)'
	elif command -v gentle-shell >/dev/null 2>&1; then
		printf '%s' 'modo por defecto: daemon (gentle-shell está en PATH)'
	else
		printf '%s' 'modo por defecto: daemon (no hay gentle-shell ni Docker corriendo)'
	fi
}

# Whether a GPU setting means GPU Whisper on this host (S6: macOS is CPU only).
gs_transcriptor_gpu_enabled() {
	case "$1" in
		on)
			[ "$(uname -s)" = "Linux" ]
			;;
		off)
			return 1
			;;
		auto)
			gs_transcriptor_has_nvidia
			;;
		*)
			return 1
			;;
	esac
}
