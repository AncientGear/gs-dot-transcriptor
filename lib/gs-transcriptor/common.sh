# shellcheck shell=sh
# Shared configuration and helpers for the gs-transcriptor CLI (T1, T5).

GS_TRANSCRIPTOR_VERSION="0.2.0"
GS_TRANSCRIPTOR_HOME="${GS_TRANSCRIPTOR_HOME:-$HOME/.local/share/gs-transcriptor}"
GS_TRANSCRIPTOR_APP_DIR="$GS_TRANSCRIPTOR_HOME/app"
GS_TRANSCRIPTOR_BIN_DIR="${GS_TRANSCRIPTOR_BIN_DIR:-$HOME/.local/bin}"
GS_TRANSCRIPTOR_CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/gs-transcriptor"
GS_TRANSCRIPTOR_INSTALL_ENV="$GS_TRANSCRIPTOR_CONFIG_DIR/install.env"
# The daemon keeps its own data (access key token, settings.json) in the
# unchanged gs-dot directory (S8).
GS_TRANSCRIPTOR_DAEMON_CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/gs-dot"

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
	elif command -v pi >/dev/null 2>&1; then
		printf '%s' 'pi'
	else
		printf '%s' 'none'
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
