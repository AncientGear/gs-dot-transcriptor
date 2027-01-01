# shellcheck shell=sh
# Local Pi engine + Cuentas helper SDK installed inside the app (S7, T5).
# Used only when gentle-shell is not found (PATH or ~/.gentle-shell/bin).

# Same exact version gentle-shell 5.1.0 wraps (Dockerfile) and auth-helper
# pins (auth-helper/package.json, src/sdk.js), so the helper and RPC engine
# agree on auth.json.
GS_TRANSCRIPTOR_PI_VERSION="1.8.0"

# Install @earendil-works/pi-coding-agent under $GS_TRANSCRIPTOR_HOME/engine
# with npm, staging the install and swapping node_modules only on success.
# Output is quiet and goes to logs/engine-npm-install.log on failure.
engine_install_local() {
	if [ "${GS_TRANSCRIPTOR_SKIP_NPM:-}" = "1" ]; then
		return 0
	fi
	if command -v gentle-shell >/dev/null 2>&1; then
		return 0
	fi
	desktop_require_node_npm || return 1
	engine_log_dir="$GS_TRANSCRIPTOR_HOME/logs"
	if ! mkdir -p "$engine_log_dir"; then
		printf 'gs-transcriptor: error: no pude crear %s\n' "$engine_log_dir" >&2
		return 1
	fi
	engine_npm_log="$engine_log_dir/engine-npm-install.log"
	engine_stage="$GS_TRANSCRIPTOR_HOME/.engine-npm.$$"
	engine_old="$GS_TRANSCRIPTOR_ENGINE_DIR/node_modules.old.$$"
	if ! mkdir -p "$engine_stage"; then
		printf 'gs-transcriptor: error: no pude preparar la instalación del motor Pi local en %s\n' "$engine_stage" >&2
		return 1
	fi
	engine_pkg="@earendil-works/pi-coding-agent@$GS_TRANSCRIPTOR_PI_VERSION"
	if ! (cd "$engine_stage" && npm install --prefix "$engine_stage" --no-audit --no-fund "$engine_pkg") >"$engine_npm_log" 2>&1; then
		rm -rf "$engine_stage"
		printf 'gs-transcriptor: error: no pude instalar el motor Pi local con npm; mirá el log en %s\n' "$engine_npm_log" >&2
		return 1
	fi
	if [ -d "$engine_stage/node_modules" ]; then
		if ! mkdir -p "$GS_TRANSCRIPTOR_ENGINE_DIR"; then
			rm -rf "$engine_stage"
			printf 'gs-transcriptor: error: no pude crear %s\n' "$GS_TRANSCRIPTOR_ENGINE_DIR" >&2
			return 1
		fi
		if [ -e "$GS_TRANSCRIPTOR_ENGINE_DIR/node_modules" ] || [ -L "$GS_TRANSCRIPTOR_ENGINE_DIR/node_modules" ]; then
			if ! mv "$GS_TRANSCRIPTOR_ENGINE_DIR/node_modules" "$engine_old"; then
				rm -rf "$engine_stage"
				printf 'gs-transcriptor: error: no pude reemplazar node_modules en %s\n' "$GS_TRANSCRIPTOR_ENGINE_DIR" >&2
				return 1
			fi
		fi
		if ! mv "$engine_stage/node_modules" "$GS_TRANSCRIPTOR_ENGINE_DIR/node_modules"; then
			if [ -e "$engine_old" ] || [ -L "$engine_old" ]; then
				mv "$engine_old" "$GS_TRANSCRIPTOR_ENGINE_DIR/node_modules" 2>/dev/null || true
			fi
			rm -rf "$engine_stage"
			printf 'gs-transcriptor: error: no pude reemplazar node_modules en %s\n' "$GS_TRANSCRIPTOR_ENGINE_DIR" >&2
			return 1
		fi
	fi
	rm -rf "$engine_stage" "$engine_old"
	if ! gs_transcriptor_ensure_engine_home; then
		return 1
	fi
	return 0
}

# Remove the installed local engine on --uninstall. The engine's own home
# (accounts) is kept for a normal uninstall and removed only with --purge.
engine_remove() {
	engine_remove_purge="${1:-0}"
	[ -d "$GS_TRANSCRIPTOR_ENGINE_DIR" ] || [ -L "$GS_TRANSCRIPTOR_ENGINE_DIR" ] || return 0
	if [ "$engine_remove_purge" = "1" ]; then
		if ! rm -rf "$GS_TRANSCRIPTOR_ENGINE_DIR"; then
			printf 'gs-transcriptor: error: no pude quitar %s\n' "$GS_TRANSCRIPTOR_ENGINE_DIR" >&2
			return 1
		fi
		printf 'gs-transcriptor: eliminado %s (ahí vivían las cuentas del motor)\n' "$GS_TRANSCRIPTOR_ENGINE_DIR"
		return 0
	fi
	engine_keep_home=0
	if [ -d "$GS_TRANSCRIPTOR_ENGINE_HOME" ]; then
		engine_keep_home=1
	fi
	for engine_entry in "$GS_TRANSCRIPTOR_ENGINE_DIR"/* "$GS_TRANSCRIPTOR_ENGINE_DIR"/.[!.]* "$GS_TRANSCRIPTOR_ENGINE_DIR"/..?*; do
		[ -e "$engine_entry" ] || [ -L "$engine_entry" ] || continue
		if [ "$engine_entry" = "$GS_TRANSCRIPTOR_ENGINE_HOME" ]; then
			continue
		fi
		if ! rm -rf "$engine_entry"; then
			printf 'gs-transcriptor: error: no pude quitar %s\n' "$engine_entry" >&2
			return 1
		fi
	done
	if [ "$engine_keep_home" = "1" ]; then
		printf 'gs-transcriptor: eliminado %s (se conservan las cuentas en %s; usá --purge para borrarlas)\n' \
			"$GS_TRANSCRIPTOR_ENGINE_DIR" "$GS_TRANSCRIPTOR_ENGINE_HOME"
	else
		rmdir "$GS_TRANSCRIPTOR_ENGINE_DIR" 2>/dev/null || true
		printf 'gs-transcriptor: eliminado %s\n' "$GS_TRANSCRIPTOR_ENGINE_DIR"
	fi
	return 0
}
