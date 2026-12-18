# shellcheck shell=sh
# Electron desktop app delivery via npm (S4, T2).

desktop_require_node_npm() {
	if ! command -v node >/dev/null 2>&1; then
		printf 'gs-transcriptor: error: falta Node.js 18 o superior; instalalo y volvé a correr install.sh\n' >&2
		return 1
	fi
	desktop_node_version=$(node --version 2>/dev/null || true)
	desktop_node_major=$(printf '%s\n' "$desktop_node_version" | sed -n '1s/^v\{0,1\}\([0-9][0-9]*\).*$/\1/p')
	case "$desktop_node_major" in
		''|*[!0-9]*)
			printf 'gs-transcriptor: error: no pude detectar la versión de Node.js; necesitás Node.js 18 o superior\n' >&2
			return 1
			;;
	esac
	if [ "$desktop_node_major" -lt 18 ]; then
		printf 'gs-transcriptor: error: necesitás Node.js 18 o superior (tenés %s); actualizá Node.js y volvé a correr install.sh\n' "$desktop_node_version" >&2
		return 1
	fi
	if ! command -v npm >/dev/null 2>&1; then
		printf 'gs-transcriptor: error: falta npm (viene con Node.js 18 o superior); instalá Node.js con npm y volvé a correr install.sh\n' >&2
		return 1
	fi
	return 0
}

# Install Electron in the installed desktop/ directory. Output from npm goes to
# the log; only a failure is printed, naming the log path.
desktop_install_electron() {
	if [ "${GS_TRANSCRIPTOR_SKIP_NPM:-}" = "1" ]; then
		return 0
	fi
	desktop_require_node_npm || return 1
	desktop_dir="$GS_TRANSCRIPTOR_APP_DIR/desktop"
	if [ ! -d "$desktop_dir" ]; then
		printf 'gs-transcriptor: error: falta %s; reinstalá con install.sh\n' "$desktop_dir" >&2
		return 1
	fi
	desktop_log_dir="$GS_TRANSCRIPTOR_HOME/logs"
	if ! mkdir -p "$desktop_log_dir"; then
		printf 'gs-transcriptor: error: no pude crear %s\n' "$desktop_log_dir" >&2
		return 1
	fi
	desktop_npm_log="$desktop_log_dir/npm-install.log"
	desktop_stage="$GS_TRANSCRIPTOR_HOME/.desktop-npm.$$"
	desktop_old="$desktop_dir/node_modules.old.$$"
	if ! mkdir -p "$desktop_stage" || ! cat "$desktop_dir/package.json" >"$desktop_stage/package.json"; then
		rm -rf "$desktop_stage"
		printf 'gs-transcriptor: error: no pude preparar la instalación de Electron en %s\n' "$desktop_stage" >&2
		return 1
	fi
	if [ -f "$desktop_dir/package-lock.json" ]; then
		cat "$desktop_dir/package-lock.json" >"$desktop_stage/package-lock.json" || { rm -rf "$desktop_stage"; return 1; }
		if ! (cd "$desktop_stage" && npm ci --no-audit --no-fund) >"$desktop_npm_log" 2>&1; then
			rm -rf "$desktop_stage"
			printf 'gs-transcriptor: error: no pude instalar la app de escritorio con npm; mirá el log en %s\n' "$desktop_npm_log" >&2
			return 1
		fi
	else
		if ! (cd "$desktop_stage" && npm install --no-audit --no-fund) >"$desktop_npm_log" 2>&1; then
			rm -rf "$desktop_stage"
			printf 'gs-transcriptor: error: no pude instalar la app de escritorio con npm; mirá el log en %s\n' "$desktop_npm_log" >&2
			return 1
		fi
	fi
	if [ -d "$desktop_stage/node_modules" ]; then
		if [ -e "$desktop_dir/node_modules" ]; then mv "$desktop_dir/node_modules" "$desktop_old" || { rm -rf "$desktop_stage"; return 1; }; fi
		if ! mv "$desktop_stage/node_modules" "$desktop_dir/node_modules"; then
			if [ -e "$desktop_old" ]; then mv "$desktop_old" "$desktop_dir/node_modules" || true; fi
			rm -rf "$desktop_stage"
			printf 'gs-transcriptor: error: no pude reemplazar node_modules en %s\n' "$desktop_dir" >&2
			return 1
		fi
	fi
	rm -rf "$desktop_stage" "$desktop_old"
	return 0
}
