#!/bin/sh
# CLI and installer tests for gs-transcriptor (T1). POSIX sh, no external runner.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
unset XDG_CONFIG_HOME XDG_DATA_HOME GS_TRANSCRIPTOR_HOME GS_TRANSCRIPTOR_BIN_DIR GS_TRANSCRIPTOR_REPO GS_TRANSCRIPTOR_REF GS_TRANSCRIPTOR_SKIP_NPM || true
GS_TRANSCRIPTOR_SKIP_NPM=1
export GS_TRANSCRIPTOR_SKIP_NPM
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
assert_not_contains() {
	case "$1" in
		*"$2"*) fail "$3: did not expect [$2]" ;;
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
assert_file_line() {
	[ -f "$1" ] || fail "$3: missing file $1"
	grep -Fx -- "$2" "$1" >/dev/null 2>&1 || fail "$3: $1 does not have line [$2]"
}
assert_file_contains() {
	[ -f "$1" ] || fail "$3: missing file $1"
	grep -F -- "$2" "$1" >/dev/null 2>&1 || fail "$3: $1 does not contain [$2]"
}
min_path() {
	mp="$TMP_ROOT/minpath.$1"
	mkdir -p "$mp"
	for c in mkdir tar rm rmdir mv ln chmod sed cat grep cut tr dirname readlink sh; do
		cp=$(command -v "$c" 2>/dev/null || true)
		[ -n "$cp" ] && ln -s "$cp" "$mp/$c"
	done
	cat >"$mp/uname" <<'EOF'
#!/bin/sh
printf '%s\n' "${STUB_OS:-Linux}"
EOF
	chmod +x "$mp/uname"
	printf '%s' "$mp"
}
node_stub() {
	cat >"$1/node" <<EOF
#!/bin/sh
printf 'node %s\n' "\$*" >>"\${STUB_LOG:-/dev/null}"
if [ "\${1:-}" = "--version" ] || [ "\${1:-}" = "-v" ]; then
	printf '%s\n' "$2"
fi
exit 0
EOF
	chmod +x "$1/node"
}
npm_stub() {
	cat >"$1/npm" <<'EOF'
#!/bin/sh
printf 'npm cwd=%s args=%s\n' "$(pwd)" "$*" >>"${STUB_LOG:-/dev/null}"
rm -rf node_modules
mkdir -p node_modules
printf 'npm noise stdout\n'
printf 'npm noise stderr\n' >&2
exit "${STUB_NPM_EXIT:-0}"
EOF
	chmod +x "$1/npm"
}
engine_npm_stub() {
	cat >"$1/npm" <<'EOF'
#!/bin/sh
printf 'npm cwd=%s args=%s\n' "$(pwd)" "$*" >>"${STUB_LOG:-/dev/null}"
printf 'npm noise stdout\n'
printf 'npm noise stderr\n' >&2
case "$*" in
	*pi-coding-agent*)
		if [ "${STUB_ENGINE_NPM_EXIT:-0}" = 0 ]; then
			rm -rf node_modules
			mkdir -p node_modules/.bin node_modules/@earendil-works/pi-coding-agent
			printf '#!/bin/sh\nexit 0\n' >node_modules/.bin/pi
			chmod +x node_modules/.bin/pi
			printf '{"name":"@earendil-works/pi-coding-agent","version":"1.8.0"}\n' >node_modules/@earendil-works/pi-coding-agent/package.json
		fi
		exit "${STUB_ENGINE_NPM_EXIT:-0}" ;;
esac
rm -rf node_modules
mkdir -p node_modules
exit "${STUB_NPM_EXIT:-0}"
EOF
	chmod +x "$1/npm"
}
gentle_shell_stub() {
	cat >"$1/gentle-shell" <<'EOF'
#!/bin/sh
printf 'gentle-shell %s\n' "$*" >>"${STUB_LOG:-/dev/null}"
exit 0
EOF
	chmod +x "$1/gentle-shell"
}
docker_stub() {
	cat >"$1/docker" <<'EOF'
#!/bin/sh
printf 'docker %s\n' "$*" >>"${STUB_LOG:-/dev/null}"
if [ "${1:-}" = "info" ]; then [ "${STUB_DOCKER_INFO:-ok}" = ok ]; exit $?; fi
exit 0
EOF
	chmod +x "$1/docker"
}
udd_stub() {
	cat >"$1/update-desktop-database" <<'EOF'
#!/bin/sh
printf 'update-desktop-database %s\n' "$*" >>"${STUB_LOG:-/dev/null}"
exit 0
EOF
	chmod +x "$1/update-desktop-database"
}
terminal_stub() {
	cat >"$1/$2" <<'EOF'
#!/bin/sh
printf '%s %s\n' "${STUB_TERM_NAME:-$0}" "$*" >"${STUB_TERM_LOG:-/dev/null}"
exit 0
EOF
	chmod +x "$1/$2"
}
notify_stub() {
	cat >"$1/$2" <<'EOF'
#!/bin/sh
printf '%s %s\n' "${STUB_NOTIFY_NAME:-$0}" "$*" >"${STUB_NOTIFY_LOG:-/dev/null}"
exit 0
EOF
	chmod +x "$1/$2"
}
SH=$(command -v dash 2>/dev/null || command -v sh)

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
case "$out" in
	*"Siguiente paso:"*"  gs-transcriptor"*) ;;
	*) fail "install next step does not mention bare gs-transcriptor: $out" ;;
esac
case "$out" in
	*"gs-transcriptor setup"*) fail "install still points at removed setup command: $out" ;;
esac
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

# --- T2: Electron via npm at install (S4) -----------------------------------
H=$(new_home t2-node-missing)
MP=$(min_path node-missing)
set +e
HOME="$H" PATH="$MP:$H/.local/bin" GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=0 \
	"$SH" "$ROOT/install.sh" >"$TMP_ROOT/out" 2>"$TMP_ROOT/err"
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "install without node should fail"
assert_eq "$(cat "$TMP_ROOT/err")" "gs-transcriptor: error: falta Node.js 22 o superior; instalalo y volvé a correr install.sh" "missing node error"
[ -x "$H/.local/share/gs-transcriptor/app/bin/gs-transcriptor" ] || fail "CLI files missing after node failure"
[ -L "$H/.local/bin/gs-transcriptor" ] || fail "bin link missing after node failure"
[ ! -e "$H/.local/share/applications/gs-transcriptor.desktop" ] || fail "menu entry created despite node failure"
pass "missing Node fails with exact Spanish error and leaves the CLI installed"

H=$(new_home t2-node-old)
MP=$(min_path node-old)
node_stub "$MP" v16.20.2
npm_stub "$MP"
: >"$H/stub.log"
set +e
HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=0 \
	"$SH" "$ROOT/install.sh" >"$TMP_ROOT/out" 2>"$TMP_ROOT/err"
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "install with old node should fail"
assert_eq "$(cat "$TMP_ROOT/err")" "gs-transcriptor: error: necesitás Node.js 22 o superior (tenés v16.20.2); actualizá Node.js y volvé a correr install.sh" "old node error"
[ -x "$H/.local/share/gs-transcriptor/app/bin/gs-transcriptor" ] || fail "CLI files missing after old node failure"
[ -L "$H/.local/bin/gs-transcriptor" ] || fail "bin link missing after old node failure"
case "$(cat "$H/stub.log" 2>/dev/null || true)" in
	*npm*) fail "npm ran with old node" ;;
esac
pass "old Node (<18) fails with exact Spanish error before npm"

H=$(new_home t5-node-21)
MP=$(min_path t5-node-21)
node_stub "$MP" v21.7.0
npm_stub "$MP"
: >"$H/stub.log"
set +e
HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=0 \
	"$SH" "$ROOT/install.sh" >"$TMP_ROOT/out" 2>"$TMP_ROOT/err"
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "install with Node 21 should fail"
assert_eq "$(cat "$TMP_ROOT/err")" "gs-transcriptor: error: necesitás Node.js 22 o superior (tenés v21.7.0); actualizá Node.js y volvé a correr install.sh" "Node 21 error"
[ -x "$H/.local/share/gs-transcriptor/app/bin/gs-transcriptor" ] && [ -L "$H/.local/bin/gs-transcriptor" ] || fail "CLI missing after Node 21 failure"
case "$(cat "$H/stub.log" 2>/dev/null || true)" in
	*npm*) fail "npm ran with Node 21" ;;
esac
[ ! -e "$H/.local/share/gs-transcriptor/engine" ] || fail "Node 21 installed the local engine"
pass "Node 21 fails with exact Node 22 Spanish error before npm"

H=$(new_home t2-npm-missing)
MP=$(min_path npm-missing)
node_stub "$MP" v22.11.0
set +e
HOME="$H" PATH="$MP:$H/.local/bin" GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=0 \
	"$SH" "$ROOT/install.sh" >"$TMP_ROOT/out" 2>"$TMP_ROOT/err"
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "install without npm should fail"
assert_eq "$(cat "$TMP_ROOT/err")" "gs-transcriptor: error: falta npm (viene con Node.js 22 o superior); instalá Node.js con npm y volvé a correr install.sh" "missing npm error"
[ -x "$H/.local/share/gs-transcriptor/app/bin/gs-transcriptor" ] && [ -L "$H/.local/bin/gs-transcriptor" ] || fail "CLI missing after npm failure"
pass "missing npm fails with exact Spanish error and keeps the CLI"

H=$(new_home t2-npm-ci)
MP=$(min_path npm-ci)
node_stub "$MP" v22.11.0
npm_stub "$MP"
udd_stub "$MP"
: >"$H/stub.log"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=0 \
	"$SH" "$ROOT/install.sh" >"$TMP_ROOT/out" 2>"$TMP_ROOT/err" || fail "npm ci install failed: $(cat "$TMP_ROOT/err")"
[ ! -s "$TMP_ROOT/err" ] || fail "npm install wrote to stderr: $(cat "$TMP_ROOT/err")"
case "$(cat "$TMP_ROOT/out")" in
	*"npm noise"*) fail "npm install was not quiet: $(cat "$TMP_ROOT/out")" ;;
esac
grep -Eq "npm cwd=$H/\.local/share/gs-transcriptor/\.desktop-npm\.[0-9]+ args=ci --no-audit --no-fund" "$H/stub.log" || fail "npm ci args and staging cwd"
[ ! -e "$H/.local/share/gs-transcriptor/app/desktop/node_modules/electron" ] || fail "repo desktop/node_modules was copied into the install"
pass "npm ci runs in the installed desktop dir with --no-audit --no-fund and quiet output"

SRC="$TMP_ROOT/src-nolock"
mkdir -p "$SRC/bin" "$SRC/lib" "$SRC/desktop"
cp "$ROOT/install.sh" "$SRC/install.sh"
cp -R "$ROOT/bin/." "$SRC/bin/"
cp -R "$ROOT/lib/." "$SRC/lib/"
cp "$ROOT/desktop/package.json" "$SRC/desktop/package.json"
H=$(new_home t2-npm-install)
MP=$(min_path npm-install)
node_stub "$MP" v22.11.0
npm_stub "$MP"
udd_stub "$MP"
: >"$H/stub.log"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" GS_TRANSCRIPTOR_SOURCE="$SRC" GS_TRANSCRIPTOR_SKIP_NPM=0 \
	"$SH" "$ROOT/install.sh" >"$TMP_ROOT/out" 2>"$TMP_ROOT/err" || fail "npm install without lockfile failed: $(cat "$TMP_ROOT/err")"
grep -Eq "npm cwd=$H/\.local/share/gs-transcriptor/\.desktop-npm\.[0-9]+ args=install --no-audit --no-fund" "$H/stub.log" || fail "npm install without lockfile"
pass "installer uses npm install when there is no package-lock.json"

H=$(new_home t2-skip-npm)
MP=$(min_path skip-npm)
HOME="$H" PATH="$MP:$H/.local/bin" GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=1 \
	"$SH" "$ROOT/install.sh" >"$TMP_ROOT/out" 2>"$TMP_ROOT/err" || fail "install with GS_TRANSCRIPTOR_SKIP_NPM=1 failed: $(cat "$TMP_ROOT/err")"
[ -x "$H/.local/share/gs-transcriptor/app/bin/gs-transcriptor" ] || fail "skip-npm install missing CLI"
[ -f "$H/.local/share/applications/gs-transcriptor.desktop" ] || fail "skip-npm install missing menu entry"
[ ! -e "$H/.local/share/gs-transcriptor/app/desktop/node_modules" ] || fail "skip-npm install had node_modules"
[ ! -e "$H/.local/share/gs-transcriptor/engine" ] || fail "skip-npm install installed the local engine"
pass "GS_TRANSCRIPTOR_SKIP_NPM=1 skips the Node/npm check and install"

H=$(new_home t2-update-npm)
MP=$(min_path update-npm)
node_stub "$MP" v22.11.0
npm_stub "$MP"
udd_stub "$MP"
: >"$H/stub.log"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=0 \
	"$SH" "$ROOT/install.sh" >/dev/null 2>"$TMP_ROOT/err" || fail "update-npm initial install failed"
: >"$H/stub.log"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" GS_TRANSCRIPTOR_SKIP_NPM=0 \
	"$H/.local/bin/gs-transcriptor" --update >"$TMP_ROOT/out" 2>"$TMP_ROOT/err" || fail "update with npm failed: $(cat "$TMP_ROOT/err")"
assert_contains "$(cat "$TMP_ROOT/out")" "actualizado" "update output with npm"
grep -Eq "npm cwd=$H/\.local/share/gs-transcriptor/\.desktop-npm\.[0-9]+ args=ci --no-audit --no-fund" "$H/stub.log" || fail "--update runs npm ci"
grep -Eq "npm cwd=$H/\.local/share/gs-transcriptor/\.engine-npm\.[0-9]+ args=install --prefix .*\.engine-npm\.[0-9]+ --no-audit --no-fund @earendil-works/pi-coding-agent@1\.8\.0$" "$H/stub.log" || fail "--update runs the local engine npm install"
pass "--update runs the npm install again"

# --- R3-004: a failed Electron npm update keeps the previous node_modules ----
OLD="$H/.local/share/gs-transcriptor/app/desktop/node_modules/.bin"
mkdir -p "$OLD"; printf 'old-electron\n' >"$OLD/electron"; chmod +x "$OLD/electron"
if HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" STUB_NPM_EXIT=1 GS_TRANSCRIPTOR_SKIP_NPM=0 \
	"$SH" -c '. "$1/lib/gs-transcriptor/common.sh"; . "$1/lib/gs-transcriptor/electron.sh"; desktop_install_electron' \
	sh "$H/.local/share/gs-transcriptor/app" >/dev/null 2>"$TMP_ROOT/err"; then
	fail "failed npm update should fail"
fi
assert_eq "$(cat "$OLD/electron")" "old-electron" "failed npm update kept previous Electron"
[ -z "$(find "$H/.local/share/gs-transcriptor" -maxdepth 1 -name '.desktop-npm.*' -print 2>/dev/null)" ] || fail "failed npm update left staging dir"
pass "a failed Electron npm update keeps the previous node_modules"

# --- T2: menu entry and icon (S5) -------------------------------------------
H=$(new_home t2-menu-linux)
MP=$(min_path menu-linux)
udd_stub "$MP"
: >"$H/stub.log"
HOME="$H" XDG_DATA_HOME="$H/custom-data" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" \
	GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=1 \
	"$SH" "$ROOT/install.sh" >/dev/null 2>"$TMP_ROOT/err" || fail "menu-linux install failed: $(cat "$TMP_ROOT/err")"
DESK="$H/custom-data/applications/gs-transcriptor.desktop"
[ -f "$DESK" ] || fail "install did not write $DESK"
[ ! -e "$H/.local/share/applications/gs-transcriptor.desktop" ] || fail "install ignored XDG_DATA_HOME"
assert_file_line "$DESK" "# gs-transcriptor-managed" "desktop marker"
assert_file_line "$DESK" "[Desktop Entry]" "desktop section"
assert_file_line "$DESK" "Name=GS Transcriptor" "desktop name"
assert_file_line "$DESK" "Exec=env GS_TRANSCRIPTOR_LAUNCHER=menu \"$H/.local/bin/gs-transcriptor\"" "desktop exec"
assert_file_line "$DESK" "Icon=$H/.local/share/gs-transcriptor/app/desktop/assets/gs-transcriptor.png" "desktop icon"
assert_file_line "$DESK" "Terminal=false" "desktop Terminal"
assert_file_line "$DESK" "Categories=AudioVideo;Utility;" "desktop categories"
[ -f "$H/.local/share/gs-transcriptor/app/desktop/assets/gs-transcriptor.png" ] || fail "icon PNG not installed"
assert_file_contains "$H/stub.log" "update-desktop-database $H/custom-data/applications" "update-desktop-database called"
pass "Linux .desktop entry respects XDG_DATA_HOME, has icon, and refreshes the database"

H=$(new_home t2-menu-macos)
MP=$(min_path menu-macos)
HOME="$H" PATH="$MP:$H/.local/bin" STUB_OS=Darwin GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=1 \
	"$SH" "$ROOT/install.sh" >/dev/null 2>"$TMP_ROOT/err" || fail "menu-macos install failed: $(cat "$TMP_ROOT/err")"
APP="$H/Applications/GS Transcriptor.app"
[ -f "$APP/Contents/Info.plist" ] || fail "macOS bundle missing Info.plist"
[ -x "$APP/Contents/MacOS/gs-transcriptor" ] || fail "macOS bundle launcher missing or not executable"
assert_file_contains "$APP/Contents/Info.plist" "<string>GS Transcriptor</string>" "macOS Info.plist name"
assert_file_contains "$APP/Contents/MacOS/gs-transcriptor" "GS_TRANSCRIPTOR_LAUNCHER=menu" "macOS launcher marker"
assert_file_contains "$APP/Contents/MacOS/gs-transcriptor" "exec $H/.local/bin/gs-transcriptor \"\$@\"" "macOS launcher execs the bin link"
[ ! -e "$H/.local/share/applications/gs-transcriptor.desktop" ] || fail "macOS install created a Linux .desktop"
pass "macOS creates ~/Applications/GS Transcriptor.app with Info.plist and launcher"

# --- R3-003: macOS launcher restores the install-time PATH -------------------
rm "$H/.local/bin/gs-transcriptor"
printf '#!/bin/sh\nprintf "%%s\\n" "$PATH"\n' >"$H/.local/bin/gs-transcriptor"
chmod +x "$H/.local/bin/gs-transcriptor"
out=$(env -i HOME="$H" "$APP/Contents/MacOS/gs-transcriptor") || fail "macOS launcher failed with empty PATH"
assert_eq "$out" "$MP:$H/.local/bin" "macOS launcher restores install-time PATH"
pass "macOS launcher restores install-time PATH under Finder/launchd"

# --- R3-001: install never overwrites a foreign menu entry -------------------
H=$(new_home r3-001)
mkdir -p "$H/.local/share/applications" "$H/Applications/GS Transcriptor.app/Contents/MacOS"
printf '[Desktop Entry]\nName=User\n' >"$H/.local/share/applications/gs-transcriptor.desktop"
printf '#!/bin/sh\necho foreign\n' >"$H/Applications/GS Transcriptor.app/Contents/MacOS/gs-transcriptor"
chmod +x "$H/Applications/GS Transcriptor.app/Contents/MacOS/gs-transcriptor"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_OS=Linux GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=1 \
	"$SH" "$ROOT/install.sh" >/dev/null 2>"$TMP_ROOT/err" || fail "r3-001 linux install failed"
assert_file_line "$H/.local/share/applications/gs-transcriptor.desktop" "Name=User" "foreign Linux entry kept"
assert_contains "$(cat "$TMP_ROOT/err")" "aviso" "Linux install warns about foreign entry"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_OS=Darwin GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=1 \
	"$SH" "$ROOT/install.sh" >/dev/null 2>"$TMP_ROOT/err" || fail "r3-001 macos install failed"
assert_file_contains "$H/Applications/GS Transcriptor.app/Contents/MacOS/gs-transcriptor" "echo foreign" "foreign macOS launcher kept"
assert_contains "$(cat "$TMP_ROOT/err")" "aviso" "macOS install warns about foreign bundle"
pass "install leaves foreign Linux and macOS menu entries untouched with a warning"

# --- T2: uninstall removes only our menu entries ----------------------------
H=$(new_home t2-uninstall-menu)
MP=$(min_path uninstall-menu)
udd_stub "$MP"
: >"$H/stub.log"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=1 \
	"$SH" "$ROOT/install.sh" >/dev/null 2>"$TMP_ROOT/err" || fail "uninstall-menu install failed"
mkdir -p "$H/.local/share/applications"
printf '[Desktop Entry]\nName=Other\n' >"$H/.local/share/applications/other.desktop"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" \
	"$H/.local/bin/gs-transcriptor" --uninstall >"$TMP_ROOT/out" 2>"$TMP_ROOT/err" || fail "uninstall-menu failed: $(cat "$TMP_ROOT/err")"
[ ! -e "$H/.local/share/applications/gs-transcriptor.desktop" ] || fail "uninstall left our .desktop"
[ -f "$H/.local/share/applications/other.desktop" ] || fail "uninstall removed another .desktop"
assert_file_contains "$H/stub.log" "update-desktop-database $H/.local/share/applications" "uninstall refreshes desktop database"
pass "Linux uninstall removes only our .desktop entry"

H=$(new_home t2-uninstall-foreign)
MP=$(min_path uninstall-foreign)
udd_stub "$MP"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=1 \
	"$SH" "$ROOT/install.sh" >/dev/null 2>"$TMP_ROOT/err" || fail "uninstall-foreign install failed"
printf '[Desktop Entry]\nName=User File\n' >"$H/.local/share/applications/gs-transcriptor.desktop"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" \
	"$H/.local/bin/gs-transcriptor" --uninstall >"$TMP_ROOT/out" 2>"$TMP_ROOT/err" || fail "uninstall-foreign failed"
assert_file_line "$H/.local/share/applications/gs-transcriptor.desktop" "Name=User File" "foreign .desktop kept"
assert_contains "$(cat "$TMP_ROOT/err")" "dejo" "uninstall warns about a foreign .desktop"
pass "uninstall never removes a .desktop file that is not ours"

H=$(new_home t2-uninstall-mac)
MP=$(min_path uninstall-mac)
HOME="$H" PATH="$MP:$H/.local/bin" STUB_OS=Darwin GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=1 \
	"$SH" "$ROOT/install.sh" >/dev/null 2>"$TMP_ROOT/err" || fail "uninstall-mac install failed"
mkdir -p "$H/Applications/Other.app/Contents"
printf 'keep\n' >"$H/Applications/Other.app/Contents/keep"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_OS=Darwin \
	"$H/.local/bin/gs-transcriptor" --uninstall >"$TMP_ROOT/out" 2>"$TMP_ROOT/err" || fail "uninstall-mac failed"
[ ! -e "$H/Applications/GS Transcriptor.app" ] || fail "macOS uninstall left our bundle"
[ -f "$H/Applications/Other.app/Contents/keep" ] || fail "macOS uninstall removed another app"
pass "macOS uninstall removes only our app bundle"

# --- T2: first run from the menu opens a terminal (S5) ----------------------
H=$(new_home t2-menu-first-run)
MP=$(min_path menu-first-run)
HOME="$H" PATH="$MP:$H/.local/bin" GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=1 \
	"$SH" "$ROOT/install.sh" >/dev/null 2>"$TMP_ROOT/err" || fail "menu-first-run install failed"
terminal_stub "$MP" x-terminal-emulator
terminal_stub "$MP" gnome-terminal
: >"$H/term.log"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_TERM_LOG="$H/term.log" STUB_TERM_NAME=x-terminal-emulator GS_TRANSCRIPTOR_LAUNCHER=menu \
	"$H/.local/bin/gs-transcriptor" </dev/null >"$TMP_ROOT/out" 2>"$TMP_ROOT/err" || fail "menu first run failed: $(cat "$TMP_ROOT/err")"
assert_file_line "$H/term.log" "x-terminal-emulator -e $H/.local/bin/gs-transcriptor" "first-run terminal command"
[ ! -e "$H/.config/gs-transcriptor" ] || fail "menu first run created config before asking"
pass "menu first run with no TTY opens the first available terminal running gs-transcriptor"

H=$(new_home t2-menu-first-run-gnome)
MP=$(min_path menu-first-run-gnome)
HOME="$H" PATH="$MP:$H/.local/bin" GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=1 \
	"$SH" "$ROOT/install.sh" >/dev/null 2>"$TMP_ROOT/err" || fail "menu-first-run-gnome install failed"
terminal_stub "$MP" gnome-terminal
: >"$H/term.log"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_TERM_LOG="$H/term.log" STUB_TERM_NAME=gnome-terminal GS_TRANSCRIPTOR_LAUNCHER=menu \
	"$H/.local/bin/gs-transcriptor" </dev/null >"$TMP_ROOT/out" 2>"$TMP_ROOT/err" || fail "menu first run with gnome-terminal failed"
assert_file_line "$H/term.log" "gnome-terminal -- $H/.local/bin/gs-transcriptor" "gnome-terminal fallback"
pass "menu first run falls back to gnome-terminal -- when x-terminal-emulator is absent"

H=$(new_home t2-menu-first-run-notify)
MP=$(min_path menu-first-run-notify)
HOME="$H" PATH="$MP:$H/.local/bin" GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=1 \
	"$SH" "$ROOT/install.sh" >/dev/null 2>"$TMP_ROOT/err" || fail "notify install failed"
notify_stub "$MP" notify-send
: >"$H/notify.log"
set +e
HOME="$H" PATH="$MP:$H/.local/bin" STUB_NOTIFY_LOG="$H/notify.log" GS_TRANSCRIPTOR_LAUNCHER=menu \
	"$H/.local/bin/gs-transcriptor" </dev/null >"$TMP_ROOT/out" 2>"$TMP_ROOT/err"
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "menu first run without terminal should fail"
assert_eq "$(cat "$TMP_ROOT/err")" "gs-transcriptor: error: no hay configuración guardada; corré gs-transcriptor --reconfigure con las opciones" "menu no-terminal error"
assert_file_contains "$H/notify.log" "no hay configuración guardada" "notify-send shows error"
pass "menu first run without a terminal shows the Spanish error via notify-send"

H=$(new_home t2-menu-first-run-zenity)
MP=$(min_path menu-first-run-zenity)
HOME="$H" PATH="$MP:$H/.local/bin" GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=1 \
	"$SH" "$ROOT/install.sh" >/dev/null 2>"$TMP_ROOT/err" || fail "zenity install failed"
notify_stub "$MP" zenity
: >"$H/zenity.log"
set +e
HOME="$H" PATH="$MP:$H/.local/bin" STUB_NOTIFY_LOG="$H/zenity.log" GS_TRANSCRIPTOR_LAUNCHER=menu \
	"$H/.local/bin/gs-transcriptor" </dev/null >"$TMP_ROOT/out" 2>"$TMP_ROOT/err"
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "menu first run without terminal (zenity) should fail"
assert_eq "$(cat "$TMP_ROOT/err")" "gs-transcriptor: error: no hay configuración guardada; corré gs-transcriptor --reconfigure con las opciones" "menu zenity error"
assert_file_contains "$H/zenity.log" "--error" "zenity used when notify-send absent"
assert_file_contains "$H/zenity.log" "no hay configuración guardada" "zenity shows error"
pass "menu first run without notify-send uses zenity"


# --- T5: local Pi engine install, selection and defaults (S7) ---------------
H=$(new_home t5-engine-npm)
MP=$(min_path t5-engine-npm)
node_stub "$MP" v22.11.0
engine_npm_stub "$MP"
: >"$H/stub.log"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=0 \
	"$SH" "$ROOT/install.sh" >"$TMP_ROOT/out" 2>"$TMP_ROOT/err" || fail "local engine npm install failed: $(cat "$TMP_ROOT/err")"
[ ! -s "$TMP_ROOT/err" ] || fail "local engine npm install wrote to stderr: $(cat "$TMP_ROOT/err")"
case "$(cat "$TMP_ROOT/out")" in
	*"npm noise"*) fail "local engine npm install was not quiet: $(cat "$TMP_ROOT/out")" ;;
esac
grep -Eq "npm cwd=$H/\.local/share/gs-transcriptor/\.engine-npm\.[0-9]+ args=install --prefix $H/\.local/share/gs-transcriptor/\.engine-npm\.[0-9]+ --no-audit --no-fund @earendil-works/pi-coding-agent@1\.8\.0$" "$H/stub.log" || fail "local engine npm args/staging: $(cat "$H/stub.log")"
[ ! -e "$H/.local/share/gs-transcriptor/engine" ] || [ -x "$H/.local/share/gs-transcriptor/engine/node_modules/.bin/pi" ] || fail "local engine npm did not install the pi binary"
[ -d "$H/.local/share/gs-transcriptor/engine/node_modules/@earendil-works/pi-coding-agent" ] || fail "local engine npm did not install the Pi SDK"
[ -z "$(find "$H/.local/share/gs-transcriptor" -maxdepth 1 -name '.engine-npm.*' -print 2>/dev/null)" ] || fail "local engine npm left staging dirs"
assert_mode "$H/.local/share/gs-transcriptor/engine/home" 700 "local engine home"
pass "without gentle-shell, install runs npm for the local Pi engine@1.8.0 in a staged prefix and creates its 0700 home"

H=$(new_home t5-engine-gentle)
MP=$(min_path t5-engine-gentle)
node_stub "$MP" v22.11.0
npm_stub "$MP"
gentle_shell_stub "$MP"
: >"$H/stub.log"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=0 \
	"$SH" "$ROOT/install.sh" >/dev/null 2>"$TMP_ROOT/err" || fail "install with gentle-shell failed: $(cat "$TMP_ROOT/err")"
[ ! -e "$H/.local/share/gs-transcriptor/engine" ] || fail "gentle-shell present still installed the local engine"
if grep -Eq '\.engine-npm|pi-coding-agent' "$H/stub.log"; then
	fail "gentle-shell present still ran the engine npm install: $(cat "$H/stub.log")"
fi
pass "with gentle-shell on PATH the installer skips the local Pi engine"

H=$(new_home t5-engine-npm-fail)
MP=$(min_path t5-engine-npm-fail)
node_stub "$MP" v22.11.0
engine_npm_stub "$MP"
: >"$H/stub.log"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=0 \
	"$SH" "$ROOT/install.sh" >/dev/null 2>"$TMP_ROOT/err" || fail "first local engine install failed: $(cat "$TMP_ROOT/err")"
ENGINE_DIR="$H/.local/share/gs-transcriptor/engine"
printf 'keep-old-engine\n' >"$ENGINE_DIR/node_modules/old-marker"
set +e
HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" GS_TRANSCRIPTOR_SOURCE="$ROOT" GS_TRANSCRIPTOR_SKIP_NPM=0 STUB_ENGINE_NPM_EXIT=1 \
	"$SH" "$ROOT/install.sh" >"$TMP_ROOT/out" 2>"$TMP_ROOT/err"
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "failed local engine npm install should fail"
assert_contains "$(cat "$TMP_ROOT/err")" "no pude instalar el motor Pi local con npm; mirá el log en $H/.local/share/gs-transcriptor/logs/engine-npm-install.log" "local engine npm failure message"
assert_file_contains "$H/.local/share/gs-transcriptor/logs/engine-npm-install.log" "npm noise stderr" "local engine npm log"
assert_eq "$(cat "$ENGINE_DIR/node_modules/old-marker")" "keep-old-engine" "failed local engine npm update kept previous node_modules"
[ -z "$(find "$H/.local/share/gs-transcriptor" -maxdepth 1 -name '.engine-npm.*' -print 2>/dev/null)" ] || fail "failed local engine npm left staging dirs"
pass "a failed local engine npm install logs the output and keeps the previous engine node_modules"

H=$(new_home t5-default-mode)
MP=$(min_path t5-default-mode)
gentle_shell_stub "$MP"
docker_stub "$MP"
run_install "$H" >/dev/null
: >"$H/stub.log"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" STUB_DOCKER_INFO=ok \
	"$H/.local/bin/gs-transcriptor" --reconfigure --gpu off --port 4511 </dev/null >/dev/null 2>"$TMP_ROOT/err" || fail "default mode (gentle-shell) reconfigure failed: $(cat "$TMP_ROOT/err")"
assert_file_contains "$H/.config/gs-transcriptor/install.env" "MODE=daemon" "gentle-shell defaults to daemon even with Docker running"
assert_file_contains "$H/.config/gs-transcriptor/install.env" "ENGINE='gentle-shell --'" "gentle-shell default engine"
if grep -F 'docker info' "$H/stub.log" >/dev/null 2>&1; then fail "gentle-shell default still checked docker info"; fi
pass "default mode is daemon with gentle-shell on PATH"

H=$(new_home t5-default-docker)
MP=$(min_path t5-default-docker)
docker_stub "$MP"
run_install "$H" >/dev/null
: >"$H/stub.log"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" STUB_DOCKER_INFO=ok \
	"$H/.local/bin/gs-transcriptor" --reconfigure --gpu off --port 4512 </dev/null >/dev/null 2>"$TMP_ROOT/err" || fail "default mode (docker) reconfigure failed: $(cat "$TMP_ROOT/err")"
assert_file_contains "$H/.config/gs-transcriptor/install.env" "MODE=docker" "docker running without gentle-shell defaults to docker"
assert_file_contains "$H/stub.log" "docker info" "default mode checks docker info"
pass "default mode is docker when gentle-shell is absent and docker info succeeds"

H=$(new_home t5-default-daemon)
MP=$(min_path t5-default-daemon)
docker_stub "$MP"
run_install "$H" >/dev/null
: >"$H/stub.log"
HOME="$H" PATH="$MP:$H/.local/bin" STUB_LOG="$H/stub.log" STUB_DOCKER_INFO=fail \
	"$H/.local/bin/gs-transcriptor" --reconfigure --gpu off --port 4513 </dev/null >/dev/null 2>"$TMP_ROOT/err" || fail "default mode (daemon fallback) reconfigure failed: $(cat "$TMP_ROOT/err")"
assert_file_contains "$H/.config/gs-transcriptor/install.env" "MODE=daemon" "docker info failure defaults to daemon"
pass "default mode is daemon when neither gentle-shell nor Docker is available"

H=$(new_home t5-mode-override)
MP=$(min_path t5-mode-override)
gentle_shell_stub "$MP"
docker_stub "$MP"
run_install "$H" >/dev/null
HOME="$H" PATH="$MP:$H/.local/bin" STUB_DOCKER_INFO=ok \
	"$H/.local/bin/gs-transcriptor" --reconfigure --mode docker --gpu off --port 4514 </dev/null >/dev/null 2>"$TMP_ROOT/err" || fail "--mode docker override failed: $(cat "$TMP_ROOT/err")"
assert_file_contains "$H/.config/gs-transcriptor/install.env" "MODE=docker" "--mode docker overrides gentle-shell default"
H=$(new_home t5-mode-override2)
MP=$(min_path t5-mode-override2)
docker_stub "$MP"
run_install "$H" >/dev/null
HOME="$H" PATH="$MP:$H/.local/bin" STUB_DOCKER_INFO=ok \
	"$H/.local/bin/gs-transcriptor" --reconfigure --mode daemon --gpu off --port 4515 </dev/null >/dev/null 2>"$TMP_ROOT/err" || fail "--mode daemon override failed: $(cat "$TMP_ROOT/err")"
assert_file_contains "$H/.config/gs-transcriptor/install.env" "MODE=daemon" "--mode daemon overrides docker default"
pass "--mode flag overrides the calculated default in both directions"

if command -v script >/dev/null 2>&1 && script -qec true /dev/null >/dev/null 2>&1; then
	H=$(new_home t5-wizard-gentle)
	run_install "$H" >/dev/null
	MP=$(min_path t5-wizard-gentle)
	gentle_shell_stub "$MP"
	docker_stub "$MP"
	out=$(printf '\n\n\n\n\n\n\n\n' | \
		script -qec "env HOME='$H' PATH='$MP:$H/.local/bin' STUB_LOG='$H/stub.log' STUB_DOCKER_INFO=ok '$H/.local/bin/gs-transcriptor' --reconfigure" /dev/null 2>&1 | tr -d '\r') || fail "wizard with gentle-shell failed: $out"
	assert_contains "$out" "gs-transcriptor: modo por defecto: daemon (gentle-shell está en PATH)" "wizard explains gentle-shell daemon default"
	assert_file_contains "$H/.config/gs-transcriptor/install.env" "MODE=daemon" "wizard gentle-shell saved daemon"
	H=$(new_home t5-wizard-docker)
	run_install "$H" >/dev/null
	MP=$(min_path t5-wizard-docker)
	docker_stub "$MP"
	out=$(printf '\n\n\n\n\n\n\n\n' | \
		script -qec "env HOME='$H' PATH='$MP:$H/.local/bin' STUB_LOG='$H/stub.log' STUB_DOCKER_INFO=ok '$H/.local/bin/gs-transcriptor' --reconfigure" /dev/null 2>&1 | tr -d '\r') || fail "wizard with docker failed: $out"
	assert_contains "$out" "gs-transcriptor: modo por defecto: docker (Docker está corriendo y gentle-shell no está en PATH)" "wizard explains docker default"
	assert_file_contains "$H/.config/gs-transcriptor/install.env" "MODE=docker" "wizard docker saved docker"
	H=$(new_home t5-wizard-fallback)
	run_install "$H" >/dev/null
	MP=$(min_path t5-wizard-fallback)
	docker_stub "$MP"
	out=$(printf '\n\n\n\n\n\n\n\n' | \
		script -qec "env HOME='$H' PATH='$MP:$H/.local/bin' STUB_LOG='$H/stub.log' STUB_DOCKER_INFO=fail '$H/.local/bin/gs-transcriptor' --reconfigure" /dev/null 2>&1 | tr -d '\r') || fail "wizard fallback failed: $out"
	assert_contains "$out" "gs-transcriptor: modo por defecto: daemon (no hay gentle-shell ni Docker corriendo)" "wizard explains daemon fallback"
	assert_file_contains "$H/.config/gs-transcriptor/install.env" "MODE=daemon" "wizard fallback saved daemon"
	pass "the wizard prints one line explaining the default mode in all three cases"
fi

H=$(new_home t5-uninstall-engine)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode daemon --gpu off --port 4516 --engine pi --whisper-model base </dev/null >/dev/null 2>&1
ENGINE_DIR="$H/.local/share/gs-transcriptor/engine"
mkdir -p "$ENGINE_DIR/node_modules/.bin" "$ENGINE_DIR/home"
printf '#!/bin/sh\nexit 0\n' >"$ENGINE_DIR/node_modules/.bin/pi"
chmod +x "$ENGINE_DIR/node_modules/.bin/pi"
SECRET="engine-home-secret-123"
printf '{"token":"%s"}\n' "$SECRET" >"$ENGINE_DIR/home/auth.json"
chmod 600 "$ENGINE_DIR/home/auth.json"
if ! out=$(run_gs "$H" --uninstall </dev/null 2>&1); then
	fail "--uninstall with local engine exited non-zero: $out"
fi
[ ! -e "$ENGINE_DIR/node_modules" ] || fail "--uninstall left the installed local engine"
[ -f "$ENGINE_DIR/home/auth.json" ] || fail "--uninstall removed the local engine accounts home without --purge"
assert_contains "$out" "se conservan las cuentas en $ENGINE_DIR/home" "uninstall says engine accounts were kept"
assert_contains "$out" "usá --purge para borrarlas" "uninstall mentions --purge for engine accounts"
assert_not_contains "$out" "$SECRET" "uninstall output"
pass "--uninstall removes the local engine but keeps its accounts home until --purge"

H=$(new_home t5-uninstall-engine-purge)
run_install "$H" >/dev/null
ENGINE_DIR="$H/.local/share/gs-transcriptor/engine"
mkdir -p "$ENGINE_DIR/node_modules/.bin" "$ENGINE_DIR/home"
printf '#!/bin/sh\nexit 0\n' >"$ENGINE_DIR/node_modules/.bin/pi"
chmod +x "$ENGINE_DIR/node_modules/.bin/pi"
SECRET="engine-purge-secret-456"
printf '{"token":"%s"}\n' "$SECRET" >"$ENGINE_DIR/home/auth.json"
chmod 600 "$ENGINE_DIR/home/auth.json"
if ! out=$(run_gs "$H" --uninstall --purge </dev/null 2>&1); then
	fail "--uninstall --purge with local engine exited non-zero: $out"
fi
[ ! -e "$ENGINE_DIR" ] || fail "--uninstall --purge left the local engine or its home"
assert_contains "$out" "eliminado $ENGINE_DIR" "purge reports local engine removal"
assert_contains "$out" "las cuentas del motor" "purge says the engine accounts were there"
assert_not_contains "$out" "$SECRET" "purge output"
pass "--uninstall --purge removes the local engine and its accounts home"

printf 'all tests passed\n'
