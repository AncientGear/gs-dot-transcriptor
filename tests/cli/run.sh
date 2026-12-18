#!/bin/sh
# CLI and installer tests for gs-transcriptor (T1). POSIX sh, no external runner.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
unset XDG_CONFIG_HOME GS_TRANSCRIPTOR_HOME GS_TRANSCRIPTOR_BIN_DIR GS_TRANSCRIPTOR_REPO GS_TRANSCRIPTOR_REF || true
TMP_ROOT=$(mktemp -d -t gs-transcriptor-cli-tests.XXXXXX)
trap 'rm -rf "$TMP_ROOT"' 0 1 2 15

fail() {
	printf 'FAIL: %s\n' "$*" >&2
	exit 1
}
pass() { printf 'ok - %s\n' "$*"; }

assert_eq() {
	[ "$1" = "$2" ] || fail "$3: expected [$2], got [$1]"
}
assert_contains() {
	case "$1" in
		*"$2"*) ;;
		*) fail "$3: expected to contain [$2], got [$1]" ;;
	esac
}
file_mode() {
	if stat -c %a "$1" >/dev/null 2>&1; then
		stat -c %a "$1"
	else
		stat -f %Lp "$1"
	fi
}
assert_mode() {
	got=$(file_mode "$1")
	[ "$got" = "$2" ] || fail "$3: mode of $1 expected $2, got $got"
}
new_home() {
	h="$TMP_ROOT/home.$1"
	mkdir -p "$h"
	printf '%s' "$h"
}
run_install() {
	HOME="$1" GS_TRANSCRIPTOR_SOURCE="$ROOT" sh "$ROOT/install.sh" 2>&1
}
run_gs() {
	home=$1
	shift
	HOME="$home" "$home/.local/bin/gs-transcriptor" "$@"
}
unexpected_msg() {
	printf "gs-transcriptor: error: argumento inesperado '%s'; uso: gs-transcriptor [--reconfigure [opciones] | --uninstall [--purge] | --update | --help | --version]" "$1"
}

# --- install, link and idempotent re-install ---------------------------------
H1=$(new_home install)
if ! out=$(run_install "$H1"); then
	fail "install exited non-zero: $out"
fi
[ -d "$H1/.local/share/gs-transcriptor/app" ] || fail "install did not create app dir"
[ -x "$H1/.local/share/gs-transcriptor/app/bin/gs-transcriptor" ] || fail "installed gs-transcriptor not executable"
[ -L "$H1/.local/bin/gs-transcriptor" ] || fail "install did not create bin symlink"
assert_eq "$(readlink "$H1/.local/bin/gs-transcriptor")" "$H1/.local/share/gs-transcriptor/app/bin/gs-transcriptor" "bin symlink target"
assert_contains "$out" "PATH" "install warns when bin dir is not on PATH"
pass "install creates app dir and bin link"

[ -L "$H1/.local/bin/gs-transcriptor" ] && [ -x "$H1/.local/share/gs-transcriptor/app/bin/gs-transcriptor" ] || fail "gs-transcriptor is not installed"
[ ! -e "$H1/.local/bin/gs-dot" ] && [ ! -L "$H1/.local/bin/gs-dot" ] || fail "install created a gs-dot link"
[ ! -e "$H1/.local/share/gs-dot" ] || fail "install created a gs-dot install dir"
pass "gs-transcriptor is installed and no gs-dot link is created"

if ! out=$(run_install "$H1"); then
	fail "re-install exited non-zero: $out"
fi
[ -L "$H1/.local/bin/gs-transcriptor" ] || fail "re-install removed bin symlink"
assert_eq "$(readlink "$H1/.local/bin/gs-transcriptor")" "$H1/.local/share/gs-transcriptor/app/bin/gs-transcriptor" "bin symlink after re-install"
[ -z "$(find "$H1/.local/share/gs-transcriptor" -maxdepth 1 -name '.app.*' -print 2>/dev/null)" ] || fail "re-install left staging dirs"
pass "re-install is idempotent"

if ! out=$(run_gs "$H1" --update 2>&1); then
	fail "update exited non-zero: $out"
fi
assert_contains "$out" "actualizado" "update output"
assert_contains "$out" "gs-transcriptor" "update mentions the command to reopen the app"
[ -x "$H1/.local/share/gs-transcriptor/app/bin/gs-transcriptor" ] || fail "update broke installed gs-transcriptor"
pass "update re-runs the local install source"

out=$(run_gs "$H1" --version)
assert_contains "$out" "gs-transcriptor " "--version output"
out=$(run_gs "$H1" --help)
assert_contains "$out" "--reconfigure" "help output"
assert_contains "$out" "--uninstall" "help output"
assert_contains "$out" "--update" "help output"
assert_contains "$out" "--help" "help output"
assert_contains "$out" "--version" "help output"
case "$out" in
	*"gs-transcriptor setup"*|*"gs-transcriptor start"*|*"status | logs"*|*"gs-transcriptor config"*)
		fail "help still describes removed commands: $out" ;;
esac
pass "help and version describe the new usage"

# --- --reconfigure with flags ------------------------------------------------
H2=$(new_home reconfigure)
run_install "$H2" >/dev/null
if ! out=$(run_gs "$H2" --reconfigure --mode daemon --gpu off --port 4321 --source-lang en \
	--target-lang es --engine pi --whisper-model base </dev/null 2>&1); then
	fail "--reconfigure with flags exited non-zero: $out"
fi
assert_contains "$out" "configuración guardada" "reconfigure output"
ENV2="$H2/.config/gs-transcriptor/install.env"
[ -f "$ENV2" ] || fail "reconfigure did not write install.env"
assert_mode "$H2/.config/gs-transcriptor" 700 "config dir"
assert_mode "$ENV2" 600 "install.env"
expected=$(cat <<'EOC'
MODE=daemon
GPU=off
PORT=4321
SOURCE_LANG=en
TARGET_LANG=es
ENGINE=pi
WHISPER_MODEL=base
EOC
)
assert_eq "$(cat "$ENV2")" "$expected" "install.env content"
pass "--reconfigure with flags writes exact config with 0600/0700"

# --- bare command without config and without TTY ----------------------------
H3=$(new_home fresh-invalid)
run_install "$H3" >/dev/null
set +e
run_gs "$H3" </dev/null >"$TMP_ROOT/out" 2>"$TMP_ROOT/err"
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "bare command without config and TTY should exit non-zero"
assert_eq "$(cat "$TMP_ROOT/err")" "gs-transcriptor: error: no hay configuración guardada; corré gs-transcriptor --reconfigure con las opciones" "no config no TTY error"
[ ! -e "$TMP_ROOT/out" ] || [ ! -s "$TMP_ROOT/out" ] || fail "no config no TTY printed to stdout"
[ ! -e "$H3/.config/gs-transcriptor" ] || fail "no config no TTY created config dir"
pass "bare command without config and TTY fails clearly and saves nothing"

# --- invalid values leave install.env unchanged ------------------------------
before=$(cat "$ENV2")
set +e
run_gs "$H2" --reconfigure --mode foo </dev/null >"$TMP_ROOT/out" 2>"$TMP_ROOT/err"
rc=$?
set -e
[ "$rc" -eq 2 ] || fail "invalid --mode expected exit 2, got $rc"
assert_eq "$(cat "$TMP_ROOT/err")" "gs-transcriptor: error: modo inválido 'foo' (usá daemon o docker)" "--mode foo error"
assert_eq "$(cat "$ENV2")" "$before" "install.env changed after invalid --mode"

set +e
run_gs "$H2" --reconfigure --port abc </dev/null >"$TMP_ROOT/out" 2>"$TMP_ROOT/err"
rc=$?
set -e
[ "$rc" -eq 2 ] || fail "invalid --port expected exit 2, got $rc"
assert_eq "$(cat "$TMP_ROOT/err")" "gs-transcriptor: error: puerto inválido 'abc' (tiene que ser un número entre 1 y 65535)" "--port abc error"
assert_eq "$(cat "$ENV2")" "$before" "install.env changed after invalid --port"
assert_mode "$ENV2" 600 "install.env after invalid input"
pass "invalid values fail with exact Spanish error and save nothing"

set +e
run_gs "$H3" --reconfigure --mode foo </dev/null >/dev/null 2>"$TMP_ROOT/err"
rc=$?
set -e
[ "$rc" -eq 2 ] || fail "fresh invalid reconfigure expected exit 2, got $rc"
[ ! -e "$H3/.config/gs-transcriptor/install.env" ] || fail "invalid reconfigure created install.env"
[ ! -e "$H3/.config/gs-transcriptor" ] || fail "invalid reconfigure created config dir"
pass "invalid reconfigure on fresh home creates nothing"

# --- removed subcommands and unexpected arguments ----------------------------
for cmd in setup start stop status logs config help update uninstall; do
	set +e
	run_gs "$H2" "$cmd" </dev/null >"$TMP_ROOT/out" 2>"$TMP_ROOT/err"
	rc=$?
	set -e
	[ "$rc" -eq 2 ] || fail "removed subcommand '$cmd' expected exit 2, got $rc"
	assert_eq "$(cat "$TMP_ROOT/err")" "$(unexpected_msg "$cmd")" "removed subcommand '$cmd' error"
done
for extra in "--update extra" "--uninstall extra" "--version extra" "--reconfigure --bogus"; do
	set -- $extra
	set +e
	run_gs "$H2" "$@" </dev/null >"$TMP_ROOT/out" 2>"$TMP_ROOT/err"
	rc=$?
	set -e
	[ "$rc" -eq 2 ] || fail "'$extra' expected exit 2, got $rc"
	last=""
	for a in "$@"; do last=$a; done
	assert_eq "$(cat "$TMP_ROOT/err")" "$(unexpected_msg "$last")" "'$extra' error"
done
assert_eq "$(cat "$ENV2")" "$before" "unexpected arguments changed install.env"
pass "removed subcommands and unexpected arguments fail with exit 2 and new usage"

# --- missing Electron -------------------------------------------------------
H4=$(new_home no-electron)
run_install "$H4" >/dev/null
run_gs "$H4" --reconfigure --mode daemon </dev/null >/dev/null 2>&1
set +e
run_gs "$H4" </dev/null >"$TMP_ROOT/out" 2>"$TMP_ROOT/err"
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "bare command without Electron should exit non-zero"
assert_eq "$(cat "$TMP_ROOT/err")" "gs-transcriptor: error: falta la app de escritorio (Electron) en $H4/.local/share/gs-transcriptor/app/desktop/node_modules/.bin/electron; reinstalá con install.sh" "missing Electron error"
[ ! -e "$H4/.local/share/gs-transcriptor/venv" ] || fail "missing Electron still created a venv"
[ ! -e "$H4/.config/gs-transcriptor/daemon.env" ] || fail "missing Electron still wrote daemon.env"
pass "missing Electron gives a clear Spanish error before starting the backend"

# --- --uninstall --purge removes only what install created -------------------
H5=$(new_home uninstall)
run_install "$H5" >/dev/null
run_gs "$H5" --reconfigure --mode daemon </dev/null >/dev/null 2>&1
mkdir -p "$H5/.config/gs-dot"
printf 'secret-token\n' >"$H5/.config/gs-dot/token"
printf 'keep\n' >"$H5/keep.txt"
mkdir -p "$H5/.config/other"
printf 'other\n' >"$H5/.config/other/keep"
if ! out=$(run_gs "$H5" --uninstall --purge 2>&1); then
	fail "--uninstall --purge exited non-zero: $out"
fi
[ ! -e "$H5/.local/share/gs-transcriptor" ] || fail "uninstall left the app/home dir"
[ ! -e "$H5/.local/bin/gs-transcriptor" ] && [ ! -L "$H5/.local/bin/gs-transcriptor" ] || fail "uninstall left the bin link"
[ ! -e "$H5/.config/gs-transcriptor" ] || fail "uninstall --purge left the config dir"
[ ! -e "$H5/.config/gs-dot" ] || fail "uninstall --purge left the daemon data dir"
[ -f "$H5/keep.txt" ] || fail "uninstall removed an unrelated home file"
[ -f "$H5/.config/other/keep" ] || fail "uninstall removed unrelated config"
assert_contains "$out" "clave de acceso" "uninstall mentions the access key"
pass "--uninstall --purge removes everything it created and nothing else"

printf 'all tests passed\n'
