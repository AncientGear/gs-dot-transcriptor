#!/bin/sh
# Regression probes for T1 installable gs-dot. Covers S2, S3, S6.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
unset XDG_CONFIG_HOME GS_DOT_HOME GS_DOT_BIN_DIR GS_DOT_REPO GS_DOT_REF || true
TMP_ROOT=$(mktemp -d -t gs-dot-regression.XXXXXX)
trap 'rm -rf "$TMP_ROOT"' 0 1 2 15

fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }
pass() { printf 'ok - %s\n' "$*"; }
assert_eq() { [ "$1" = "$2" ] || fail "$3: expected [$2], got [$1]"; }
assert_mode() {
	if stat -c %a "$1" >/dev/null 2>&1; then got=$(stat -c %a "$1"); else got=$(stat -f %Lp "$1"); fi
	[ "$got" = "$2" ] || fail "$3: mode of $1 expected $2, got $got"
}
new_home() { h="$TMP_ROOT/home.$1"; mkdir -p "$h"; printf '%s' "$h"; }
install_home() {
	HOME="$1" XDG_CONFIG_HOME="$1/.config" GS_DOT_SOURCE="$ROOT" sh "$ROOT/install.sh" >/dev/null 2>&1
}
gs_in() {
	home=$1; shift
	HOME="$home" XDG_CONFIG_HOME="$home/.config" "$home/.local/bin/gs-dot" "$@"
}

# S2: HOME with spaces, install and CLI work
H=$(new_home spaces); H="$H/home with spaces"; mkdir -p "$H"
HOME="$H" XDG_CONFIG_HOME="$H/.config" GS_DOT_SOURCE="$ROOT" sh "$ROOT/install.sh" >/dev/null 2>&1 || fail "install HOME with spaces"
[ -L "$H/.local/bin/gs-dot" ] && [ -x "$H/.local/share/gs-dot/app/bin/gs-dot" ] || fail "spaces install layout"
gs_in "$H" setup --mode daemon --gpu off --port 4501 --engine pi </dev/null >/dev/null 2>&1 || fail "setup HOME with spaces"
assert_eq "$(gs_in "$H" config | grep '^PORT=')" "PORT=4501" "config PORT with spaces"
pass "HOME with spaces"

# S2/S3: GS_DOT_HOME set to an existing unrelated dir preserves everything except app/
H=$(new_home unrelated); U="$H/unrelated"; mkdir -p "$U/other"
printf 'keep\n' >"$U/keep.txt"; printf 'other\n' >"$U/other/keep"; printf 'tmp\n' >"$U/.app.tmp.keep"
HOME="$H" XDG_CONFIG_HOME="$H/.config" GS_DOT_HOME="$U" GS_DOT_BIN_DIR="$H/bin" GS_DOT_SOURCE="$ROOT" sh "$ROOT/install.sh" >/dev/null 2>&1 || fail "install into unrelated GS_DOT_HOME"
HOME="$H" XDG_CONFIG_HOME="$H/.config" GS_DOT_HOME="$U" GS_DOT_BIN_DIR="$H/bin" "$U/app/bin/gs-dot" uninstall --purge >/dev/null 2>&1 || fail "uninstall from unrelated GS_DOT_HOME"
[ -f "$U/keep.txt" ] && [ -f "$U/other/keep" ] && [ -f "$U/.app.tmp.keep" ] || fail "unrelated GS_DOT_HOME contents lost"
[ ! -e "$U/app" ] || fail "uninstall left app"
pass "GS_DOT_HOME unrelated dir preserved"

# S3: setup validates every option, writes nothing on error, 0700/0600, ENGINE not executed
H=$(new_home setup); install_home "$H"
ENV="$H/.config/gs-dot/install.env"
gs_in "$H" setup --mode daemon --gpu off --port 4321 --source-lang en --target-lang es --engine "pi \$(touch $TMP_ROOT/PWN)" --whisper-model base </dev/null >/dev/null 2>&1 || fail "valid setup"
[ ! -e "$TMP_ROOT/PWN" ] || fail "ENGINE executed on load"
gs_in "$H" config >/dev/null 2>&1 || fail "config load"
gs_in "$H" status >/dev/null 2>&1 || true
[ ! -e "$TMP_ROOT/PWN" ] || fail "ENGINE executed on config/status"
assert_mode "$H/.config/gs-dot" 700 "config dir"; assert_mode "$ENV" 600 "install.env"
before=$(cat "$ENV")
bad() {
	set +e; gs_in "$H" setup "$@" </dev/null >/dev/null 2>"$TMP_ROOT/err"; rc=$?; set -e
	[ "$rc" -eq 2 ] || fail "setup $* expected exit 2, got $rc"
	[ -s "$TMP_ROOT/err" ] || fail "setup $* printed no error"
	assert_eq "$(cat "$ENV")" "$before" "config changed after setup $*"
}
bad --mode foo; bad --gpu maybe; bad --port 0; bad --port 65536; bad --source-lang fr
bad --target-lang fr; bad --whisper-model large; bad --engine ""; bad --engine; bad --bogus
Hf=$(new_home fresh); install_home "$Hf"
set +e; HOME="$Hf" XDG_CONFIG_HOME="$Hf/.config" "$Hf/.local/bin/gs-dot" setup --mode foo </dev/null >/dev/null 2>&1; rc=$?; set -e
[ "$rc" -ne 0 ] && [ ! -e "$Hf/.config" ] || fail "invalid fresh setup wrote config"
pass "setup validation, perms, ENGINE injection"

# S3: uninstall non-TTY keeps config; --purge removes it and nothing else
H=$(new_home unkeep); install_home "$H"
gs_in "$H" setup --mode daemon </dev/null >/dev/null 2>&1
printf 'secret\n' >"$H/.config/gs-dot/token"; mkdir -p "$H/.config/other"; printf 'x\n' >"$H/.config/other/keep"
gs_in "$H" uninstall </dev/null >/dev/null 2>&1 || fail "uninstall non-TTY"
[ -d "$H/.config/gs-dot" ] && [ -f "$H/.config/gs-dot/token" ] || fail "non-TTY uninstall removed config"
[ -f "$H/.config/other/keep" ] || fail "uninstall removed unrelated config"
install_home "$H" || fail "reinstall before purge"
gs_in "$H" uninstall --purge </dev/null >/dev/null 2>&1 || fail "uninstall --purge"
[ ! -e "$H/.config/gs-dot" ] || fail "uninstall --purge left config"
[ -f "$H/.config/other/keep" ] || fail "uninstall --purge removed unrelated config"
pass "uninstall keeps/purges config only"

# S3: uninstall must NOT delete a regular file at BIN_DIR/gs-dot not owned by gs-dot
H=$(new_home regfile); install_home "$H"
gs_in "$H" setup --mode daemon </dev/null >/dev/null 2>&1
rm "$H/.local/bin/gs-dot"; printf 'user file\n' >"$H/.local/bin/gs-dot"
HOME="$H" XDG_CONFIG_HOME="$H/.config" "$H/.local/share/gs-dot/app/bin/gs-dot" uninstall --purge >/dev/null 2>&1 || fail "uninstall with regular file"
[ -f "$H/.local/bin/gs-dot" ] || fail "uninstall deleted a user's regular file at BIN_DIR/gs-dot"
assert_eq "$(cat "$H/.local/bin/gs-dot")" "user file" "regular file content"
pass "uninstall preserves non-owned regular file"

# S2: interrupted install leaves previous app intact
H=$(new_home intr); install_home "$H"; printf 'v1\n' >"$H/.local/share/gs-dot/app/MARKER"
REAL_TAR=$(command -v tar); WRAP="$TMP_ROOT/wrap"; mkdir -p "$WRAP"
cat >"$WRAP/tar" <<WEOF
#!/bin/sh
case " \$* " in *" -cf "*) kill -TERM "\$PPID" 2>/dev/null || true ;; esac
exec "$REAL_TAR" "\$@"
WEOF
chmod +x "$WRAP/tar"
HOME="$H" XDG_CONFIG_HOME="$H/.config" PATH="$WRAP:$PATH" GS_DOT_SOURCE="$ROOT" sh "$ROOT/install.sh" >/dev/null 2>&1 || true
[ -f "$H/.local/share/gs-dot/app/MARKER" ] && [ -x "$H/.local/share/gs-dot/app/bin/gs-dot" ] || fail "interrupted install lost previous app"
install_home "$H" || fail "reinstall after interruption"
pass "interrupted install preserves previous app"

# S2: dash install when dash is available
if command -v dash >/dev/null 2>&1; then
	H=$(new_home dash)
	HOME="$H" XDG_CONFIG_HOME="$H/.config" GS_DOT_SOURCE="$ROOT" dash "$ROOT/install.sh" >/dev/null 2>&1 || fail "dash install"
	[ -L "$H/.local/bin/gs-dot" ] && [ -x "$H/.local/share/gs-dot/app/bin/gs-dot" ] || fail "dash install layout"
	pass "dash install"
fi

# S3: git install update uses git pull --ff-only
if command -v git >/dev/null 2>&1; then
	R="$TMP_ROOT/repo"; mkdir -p "$R"; cp "$ROOT/install.sh" "$R/"; cp -R "$ROOT/bin" "$ROOT/lib" "$R/"
	printf 'v1\n' >"$R/REPO_MARKER"
	(cd "$R" && git init -q -b main && git -c user.email=a@b -c user.name=t add -A && git -c user.email=a@b -c user.name=t commit -q -m v1)
	H=$(new_home git)
	HOME="$H" XDG_CONFIG_HOME="$H/.config" GS_DOT_REPO="$R" GS_DOT_REF=main sh "$ROOT/install.sh" >/dev/null 2>&1 || fail "git install"
	printf 'v2\n' >"$R/REPO_MARKER"
	(cd "$R" && git -c user.email=a@b -c user.name=t add -A && git -c user.email=a@b -c user.name=t commit -q -m v2)
	gs_in "$H" update >/dev/null 2>&1 || fail "git update"
	assert_eq "$(cat "$H/.local/share/gs-dot/app/REPO_MARKER")" "v2" "git update marker"
	pass "git update"
fi

# S3: --port rejects leading zeros and overlong numbers without shell noise
H=$(new_home port); install_home "$H"
for p in 080 99999999999999999999; do
	set +e; gs_in "$H" setup --mode daemon --port "$p" </dev/null >/dev/null 2>"$TMP_ROOT/err"; rc=$?; set -e
	[ "$rc" -eq 2 ] || fail "port $p expected exit 2, got $rc"
	if grep -q "Illegal number" "$TMP_ROOT/err"; then fail "port $p leaked a shell error"; fi
done
pass "port validation"

# S2: the installer never overwrites a user's own regular file at BIN_DIR/gs-dot
H=$(new_home owned); mkdir -p "$H/.local/bin"; printf 'mine\n' >"$H/.local/bin/gs-dot"
set +e; HOME="$H" XDG_CONFIG_HOME="$H/.config" GS_DOT_SOURCE="$ROOT" sh "$ROOT/install.sh" >/dev/null 2>&1; rc=$?; set -e
[ "$rc" -ne 0 ] || fail "install over a user file should fail"
assert_eq "$(cat "$H/.local/bin/gs-dot")" "mine" "user file kept by install"
pass "install keeps a user's own gs-dot file"

printf 'all regression tests passed\n'
