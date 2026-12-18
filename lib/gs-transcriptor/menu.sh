# shellcheck shell=sh
# Desktop menu entry (S5, T2) and the first-run terminal handoff.

MENU_MARKER="# gs-transcriptor-managed"

menu_refresh_linux() {
	if command -v update-desktop-database >/dev/null 2>&1; then
		update-desktop-database "$1" >/dev/null 2>&1 || true
	fi
}

menu_desktop_exec_quote() {
	printf '%s' "$1" | sed \
		-e 's/\\/\\\\/g' \
		-e 's/"/\\"/g' \
		-e 's/`/\\`/g' \
		-e 's/\$/\\$/g' \
		-e 's/%/%%/g'
}

menu_install_linux() {
	menu_data_home="${XDG_DATA_HOME:-$HOME/.local/share}"
	menu_apps_dir="$menu_data_home/applications"
	menu_desktop="$menu_apps_dir/gs-transcriptor.desktop"
	menu_icon="$GS_TRANSCRIPTOR_APP_DIR/desktop/assets/gs-transcriptor.png"
	menu_bin="$GS_TRANSCRIPTOR_BIN_DIR/gs-transcriptor"
	if [ -e "$menu_desktop" ] && ! grep -F -- "$MENU_MARKER" "$menu_desktop" >/dev/null 2>&1; then
		printf 'gs-transcriptor: aviso: dejo %s: no es la entrada que creó el instalador\n' "$menu_desktop" >&2
		return 0
	fi
	if ! mkdir -p "$menu_apps_dir"; then
		printf 'gs-transcriptor: error: no pude crear %s\n' "$menu_apps_dir" >&2
		return 1
	fi
	menu_tmp="$menu_desktop.tmp.$$"
	if ! {
		printf '%s\n' "$MENU_MARKER"
		printf '[Desktop Entry]\n'
		printf 'Type=Application\n'
		printf 'Version=1.0\n'
		printf 'Name=GS Transcriptor\n'
		printf 'Comment=Transcribe y traduce el audio del sistema\n'
		printf 'Exec=env GS_TRANSCRIPTOR_LAUNCHER=menu "%s"\n' "$(menu_desktop_exec_quote "$menu_bin")"
		printf 'Icon=%s\n' "$menu_icon"
		printf 'Terminal=false\n'
		printf 'Categories=AudioVideo;Utility;\n'
	} >"$menu_tmp"; then
		rm -f "$menu_tmp"
		printf 'gs-transcriptor: error: no pude escribir %s\n' "$menu_desktop" >&2
		return 1
	fi
	if ! mv "$menu_tmp" "$menu_desktop"; then
		rm -f "$menu_tmp"
		printf 'gs-transcriptor: error: no pude escribir %s\n' "$menu_desktop" >&2
		return 1
	fi
	chmod 644 "$menu_desktop" 2>/dev/null || true
	menu_refresh_linux "$menu_apps_dir"
	return 0
}

menu_install_macos() {
	menu_app="$HOME/Applications/GS Transcriptor.app"
	menu_contents="$menu_app/Contents"
	menu_macos_dir="$menu_contents/MacOS"
	menu_exec="$menu_macos_dir/gs-transcriptor"
	menu_bin="$GS_TRANSCRIPTOR_BIN_DIR/gs-transcriptor"
	if [ -e "$menu_app" ] && { [ ! -f "$menu_exec" ] || ! grep -F -- "$MENU_MARKER" "$menu_exec" >/dev/null 2>&1; }; then
		printf 'gs-transcriptor: aviso: dejo %s: no es el lanzador que creó el instalador\n' "$menu_app" >&2
		return 0
	fi
	if ! mkdir -p "$menu_macos_dir"; then
		printf 'gs-transcriptor: error: no pude crear %s\n' "$menu_macos_dir" >&2
		return 1
	fi
	menu_plist_tmp="$menu_contents/Info.plist.tmp.$$"
	if ! cat >"$menu_plist_tmp" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleName</key>
	<string>GS Transcriptor</string>
	<key>CFBundleDisplayName</key>
	<string>GS Transcriptor</string>
	<key>CFBundleIdentifier</key>
	<string>com.ancientgear.gs-transcriptor.launcher</string>
	<key>CFBundlePackageType</key>
	<string>APPL</string>
	<key>CFBundleVersion</key>
	<string>0.2.0</string>
	<key>CFBundleExecutable</key>
	<string>gs-transcriptor</string>
	<key>LSMinimumSystemVersion</key>
	<string>13.0</string>
</dict>
</plist>
EOF
	then
		rm -f "$menu_plist_tmp"
		printf 'gs-transcriptor: error: no pude escribir %s\n' "$menu_contents/Info.plist" >&2
		return 1
	fi
	if ! mv "$menu_plist_tmp" "$menu_contents/Info.plist"; then
		rm -f "$menu_plist_tmp"
		printf 'gs-transcriptor: error: no pude escribir %s\n' "$menu_contents/Info.plist" >&2
		return 1
	fi
	menu_exec_tmp="$menu_exec.tmp.$$"
	menu_bin_quoted=$(gs_transcriptor_quote "$menu_bin")
	if ! {
		printf '#!/bin/sh\n'
		printf '%s: launcher removed by gs-transcriptor --uninstall\n' "$MENU_MARKER"
		printf 'GS_TRANSCRIPTOR_LAUNCHER=menu\n'
		printf 'export GS_TRANSCRIPTOR_LAUNCHER\n'
		printf 'PATH=%s\n' "$(gs_transcriptor_quote "${PATH:-/usr/bin:/bin}")"
		printf 'export PATH\n'
		printf 'exec %s "$@"\n' "$menu_bin_quoted"
	} >"$menu_exec_tmp"; then
		rm -f "$menu_exec_tmp"
		printf 'gs-transcriptor: error: no pude escribir %s\n' "$menu_exec" >&2
		return 1
	fi
	if ! chmod 755 "$menu_exec_tmp" || ! mv "$menu_exec_tmp" "$menu_exec"; then
		rm -f "$menu_exec_tmp"
		printf 'gs-transcriptor: error: no pude escribir %s\n' "$menu_exec" >&2
		return 1
	fi
	return 0
}

menu_install() {
	case "$(uname -s)" in
		Linux) menu_install_linux ;;
		Darwin) menu_install_macos ;;
		*) return 0 ;;
	esac
}

menu_remove_linux() {
	menu_data_home="${XDG_DATA_HOME:-$HOME/.local/share}"
	menu_apps_dir="$menu_data_home/applications"
	menu_desktop="$menu_apps_dir/gs-transcriptor.desktop"
	if [ -f "$menu_desktop" ]; then
		if grep -F -- "$MENU_MARKER" "$menu_desktop" >/dev/null 2>&1; then
			if ! rm -f "$menu_desktop"; then
				printf 'gs-transcriptor: error: no pude quitar %s\n' "$menu_desktop" >&2
				return 1
			fi
			menu_refresh_linux "$menu_apps_dir"
			rmdir "$menu_apps_dir" 2>/dev/null || true
		else
			printf 'gs-transcriptor: aviso: dejo %s: no es la entrada que creó el instalador\n' "$menu_desktop" >&2
		fi
	fi
	return 0
}

menu_remove_macos() {
	menu_app="$HOME/Applications/GS Transcriptor.app"
	menu_exec="$menu_app/Contents/MacOS/gs-transcriptor"
	if [ -f "$menu_exec" ]; then
		if grep -F -- "$MENU_MARKER" "$menu_exec" >/dev/null 2>&1; then
			if ! rm -rf "$menu_app"; then
				printf 'gs-transcriptor: error: no pude quitar %s\n' "$menu_app" >&2
				return 1
			fi
			rmdir "$HOME/Applications" 2>/dev/null || true
		else
			printf 'gs-transcriptor: aviso: dejo %s: no es el lanzador que creó el instalador\n' "$menu_app" >&2
		fi
	elif [ -e "$menu_app" ]; then
		printf 'gs-transcriptor: aviso: dejo %s: no es el lanzador que creó el instalador\n' "$menu_app" >&2
	fi
	return 0
}

menu_remove() {
	case "$(uname -s)" in
		Linux) menu_remove_linux ;;
		Darwin) menu_remove_macos ;;
		*) return 0 ;;
	esac
}

# First run from the menu has no TTY: open a terminal running the bare command
# so the wizard can ask. Returns 1 when no terminal is available.
menu_first_run_launch() {
	menu_bin="$GS_TRANSCRIPTOR_BIN_DIR/gs-transcriptor"
	if [ ! -e "$menu_bin" ] && [ ! -L "$menu_bin" ]; then
		menu_bin="${SELF:-gs-transcriptor}"
	fi
	case "$(uname -s)" in
		Darwin)
			if command -v osascript >/dev/null 2>&1; then
				menu_bin_quoted=$(gs_transcriptor_quote "$menu_bin")
				menu_script="GS_TRANSCRIPTOR_LAUNCHER= $menu_bin_quoted"
				menu_as=$(printf '%s' "$menu_script" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')
				if osascript -e "tell application \"Terminal\" to do script \"$menu_as\"" -e 'tell application "Terminal" to activate' >/dev/null 2>&1; then
					return 0
				fi
			fi
			if command -v open >/dev/null 2>&1; then
				if open -a Terminal "$menu_bin" >/dev/null 2>&1; then
					return 0
				fi
			fi
			;;
		*)
			if command -v x-terminal-emulator >/dev/null 2>&1; then
				if GS_TRANSCRIPTOR_LAUNCHER= x-terminal-emulator -e "$menu_bin"; then return 0; fi
				return 1
			elif command -v gnome-terminal >/dev/null 2>&1; then
				if GS_TRANSCRIPTOR_LAUNCHER= gnome-terminal -- "$menu_bin"; then return 0; fi
				return 1
			elif command -v konsole >/dev/null 2>&1; then
				if GS_TRANSCRIPTOR_LAUNCHER= konsole -e "$menu_bin"; then return 0; fi
				return 1
			elif command -v xfce4-terminal >/dev/null 2>&1; then
				if GS_TRANSCRIPTOR_LAUNCHER= xfce4-terminal -x "$menu_bin"; then return 0; fi
				return 1
			elif command -v xterm >/dev/null 2>&1; then
				if GS_TRANSCRIPTOR_LAUNCHER= xterm -e "$menu_bin"; then return 0; fi
				return 1
			fi
			;;
	esac
	return 1
}

menu_show_first_run_error() {
	menu_error='gs-transcriptor: error: no hay configuración guardada; corré gs-transcriptor --reconfigure con las opciones'
	printf '%s\n' "$menu_error" >&2
	if command -v notify-send >/dev/null 2>&1; then
		notify-send "GS Transcriptor" "$menu_error" >/dev/null 2>&1 || true
	elif command -v zenity >/dev/null 2>&1; then
		zenity --error --text "$menu_error" >/dev/null 2>&1 || true
	elif command -v osascript >/dev/null 2>&1; then
		osascript -e 'display alert "GS Transcriptor" message "no hay configuración guardada; corré gs-transcriptor --reconfigure con las opciones"' >/dev/null 2>&1 || true
	fi
	return 0
}
