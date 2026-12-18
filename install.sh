#!/bin/sh
# One-line installer for gs-transcriptor (S2, S8).
#
#   curl -fsSL https://raw.githubusercontent.com/AncientGear/gs-dot-transcriptor/main/install.sh | sh
#
# Installs the app under ${GS_TRANSCRIPTOR_HOME:-$HOME/.local/share/gs-transcriptor}/app
# and links bin/gs-transcriptor into ${GS_TRANSCRIPTOR_BIN_DIR:-$HOME/.local/bin}.
# Never needs root. Re-running it updates the install in place.
#
# Overrides (also used by the tests):
#   GS_TRANSCRIPTOR_SOURCE   local directory to copy instead of downloading
#   GS_TRANSCRIPTOR_REPO     git repository URL (default GitHub repo)
#   GS_TRANSCRIPTOR_REF      branch, tag or ref to download (default main)
#   GS_TRANSCRIPTOR_HOME     install root (default ~/.local/share/gs-transcriptor)
#   GS_TRANSCRIPTOR_BIN_DIR  where to put the gs-transcriptor link (default ~/.local/bin)
#   GS_TRANSCRIPTOR_SKIP_NPM skip Node/npm, Electron and local Pi engine install (tests)
set -eu

REPO_URL="${GS_TRANSCRIPTOR_REPO:-https://github.com/AncientGear/gs-dot-transcriptor}"
REF="${GS_TRANSCRIPTOR_REF:-main}"
GS_HOME="${GS_TRANSCRIPTOR_HOME:-$HOME/.local/share/gs-transcriptor}"
APP_DIR="$GS_HOME/app"
BIN_DIR="${GS_TRANSCRIPTOR_BIN_DIR:-$HOME/.local/bin}"
SOURCE="${GS_TRANSCRIPTOR_SOURCE:-}"

info() { printf 'gs-transcriptor: %s\n' "$*"; }
err() {
	printf 'gs-transcriptor: error: %s\n' "$*" >&2
	exit 1
}

mkdir -p "$GS_HOME" || err "no pude crear $GS_HOME"
TMP_APP="$GS_HOME/.app.tmp.$$"
OLD_APP="$GS_HOME/.app.old.$$"
cleanup() {
	rm -rf "$TMP_APP"
}
trap cleanup 0 1 2 15
mkdir -p "$TMP_APP" || err "no pude crear $TMP_APP"

if [ -n "$SOURCE" ]; then
	[ -d "$SOURCE" ] || err "GS_TRANSCRIPTOR_SOURCE no es un directorio: $SOURCE"
	info "copiando desde $SOURCE"
	if ! (cd "$SOURCE" && tar \
		--exclude='./.git' \
		--exclude='./.venv' \
		--exclude='./desktop/node_modules' \
		--exclude='./data' \
		--exclude='__pycache__' \
		--exclude='.pytest_cache' \
		-cf - .) | (cd "$TMP_APP" && tar -xf -); then
		err "no pude copiar $SOURCE"
	fi
	printf '%s\n' "$SOURCE" >"$TMP_APP/.gs-transcriptor-source"
else
	if command -v git >/dev/null 2>&1; then
		info "descargando con git ($REPO_URL, ref $REF)"
		if ! git clone --quiet --depth 1 --branch "$REF" "$REPO_URL" "$TMP_APP"; then
			err "no pude clonar $REPO_URL (ref $REF)"
		fi
	else
		command -v curl >/dev/null 2>&1 || err "falta curl y git; no puedo descargar el repo"
		command -v tar >/dev/null 2>&1 || err "falta tar; no puedo descomprimir el repo"
		tarball="${REPO_URL%.git}/archive/refs/heads/${REF}.tar.gz"
		info "descargando $tarball"
		if ! curl -fsSL "$tarball" | tar -xz -C "$TMP_APP" --strip-components=1; then
			err "no pude descargar $tarball"
		fi
	fi
fi

[ -f "$TMP_APP/bin/gs-transcriptor" ] || err "la descarga no contiene bin/gs-transcriptor"

# Swap the new copy in place, keeping the previous one until the move works.
if [ -e "$APP_DIR" ] || [ -L "$APP_DIR" ]; then
	rm -rf "$OLD_APP"
	mv "$APP_DIR" "$OLD_APP" || err "no pude mover la instalación anterior"
	if ! mv "$TMP_APP" "$APP_DIR"; then
		mv "$OLD_APP" "$APP_DIR" 2>/dev/null || true
		err "no pude instalar en $APP_DIR"
	fi
	rm -rf "$OLD_APP"
else
	mv "$TMP_APP" "$APP_DIR" || err "no pude instalar en $APP_DIR"
fi
chmod +x "$APP_DIR/bin/gs-transcriptor" 2>/dev/null || true

mkdir -p "$BIN_DIR" || err "no pude crear $BIN_DIR"
if [ -e "$BIN_DIR/gs-transcriptor" ] && [ ! -L "$BIN_DIR/gs-transcriptor" ]; then
	# Never overwrite a command the user put there themselves.
	err "ya existe $BIN_DIR/gs-transcriptor y no es un enlace del instalador; movelo o borralo y volvé a correr el instalador"
fi
ln -sf "$APP_DIR/bin/gs-transcriptor" "$BIN_DIR/gs-transcriptor" || err "no pude crear el enlace $BIN_DIR/gs-transcriptor"

# The CLI is already installed and linked at this point, so a missing Node or
# npm leaves a working base the user can retry after installing the tool.
# shellcheck disable=SC1090
. "$APP_DIR/lib/gs-transcriptor/common.sh"
# shellcheck disable=SC1090
. "$APP_DIR/lib/gs-transcriptor/electron.sh"
# shellcheck disable=SC1090
. "$APP_DIR/lib/gs-transcriptor/engine.sh"
# shellcheck disable=SC1090
. "$APP_DIR/lib/gs-transcriptor/menu.sh"
if ! desktop_install_electron; then
	exit 1
fi
if ! engine_install_local; then
	exit 1
fi
if ! menu_install; then
	exit 1
fi

case ":${PATH:-}:" in
	*":$BIN_DIR:"*) ;;
	*)
		printf 'gs-transcriptor: aviso: %s no está en PATH; agregalo para usar "gs-transcriptor" desde cualquier lado\n' "$BIN_DIR" >&2
		;;
esac

info "instalado en $APP_DIR"
info "enlace: $BIN_DIR/gs-transcriptor"
printf '\nSiguiente paso:\n  gs-transcriptor\n'
