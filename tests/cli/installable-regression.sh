#!/bin/sh
# Regression probes for T1 installable gs-transcriptor. Covers S2, S3, S6.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
unset XDG_CONFIG_HOME XDG_DATA_HOME GS_TRANSCRIPTOR_HOME GS_TRANSCRIPTOR_BIN_DIR GS_TRANSCRIPTOR_REPO GS_TRANSCRIPTOR_REF GS_TRANSCRIPTOR_SKIP_NPM || true
GS_TRANSCRIPTOR_SKIP_NPM=1
export GS_TRANSCRIPTOR_SKIP_NPM
TMP_ROOT=$(mktemp -d -t gs-transcriptor-regression.XXXXXX)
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
	HOME="$1" XDG_CONFIG_HOME="$1/.config" GS_TRANSCRIPTOR_SOURCE="$ROOT" sh "$ROOT/install.sh" >/dev/null 2>&1
}
gs_in() {
	home=$1; shift
	HOME="$home" XDG_CONFIG_HOME="$home/.config" "$home/.local/bin/gs-transcriptor" "$@"
}

# S2: HOME with spaces, install and CLI work
H=$(new_home spaces); H="$H/home with spaces"; mkdir -p "$H"
HOME="$H" XDG_CONFIG_HOME="$H/.config" GS_TRANSCRIPTOR_SOURCE="$ROOT" sh "$ROOT/install.sh" >/dev/null 2>&1 || fail "install HOME with spaces"
[ -L "$H/.local/bin/gs-transcriptor" ] && [ -x "$H/.local/share/gs-transcriptor/app/bin/gs-transcriptor" ] || fail "spaces install layout"
gs_in "$H" --reconfigure --mode daemon --gpu off --port 4501 --engine pi </dev/null >/dev/null 2>&1 || fail "reconfigure HOME with spaces"
assert_eq "$(grep '^PORT=' "$H/.config/gs-transcriptor/install.env")" "PORT=4501" "install.env PORT with spaces"
pass "HOME with spaces"

# S2/S3: GS_TRANSCRIPTOR_HOME set to an existing unrelated dir preserves everything except app/
H=$(new_home unrelated); U="$H/unrelated"; mkdir -p "$U/other"
printf 'keep\n' >"$U/keep.txt"; printf 'other\n' >"$U/other/keep"; printf 'tmp\n' >"$U/.app.tmp.keep"
HOME="$H" XDG_CONFIG_HOME="$H/.config" GS_TRANSCRIPTOR_HOME="$U" GS_TRANSCRIPTOR_BIN_DIR="$H/bin" GS_TRANSCRIPTOR_SOURCE="$ROOT" sh "$ROOT/install.sh" >/dev/null 2>&1 || fail "install into unrelated GS_TRANSCRIPTOR_HOME"
HOME="$H" XDG_CONFIG_HOME="$H/.config" GS_TRANSCRIPTOR_HOME="$U" GS_TRANSCRIPTOR_BIN_DIR="$H/bin" "$U/app/bin/gs-transcriptor" --uninstall --purge >/dev/null 2>&1 || fail "uninstall from unrelated GS_TRANSCRIPTOR_HOME"
[ -f "$U/keep.txt" ] && [ -f "$U/other/keep" ] && [ -f "$U/.app.tmp.keep" ] || fail "unrelated GS_TRANSCRIPTOR_HOME contents lost"
[ ! -e "$U/app" ] || fail "uninstall left app"
pass "GS_TRANSCRIPTOR_HOME unrelated dir preserved"

# S3: reconfigure validates every option, writes nothing on error, 0700/0600, ENGINE not executed
H=$(new_home reconfigure); install_home "$H"
ENV="$H/.config/gs-transcriptor/install.env"
gs_in "$H" --reconfigure --mode daemon --gpu off --port 4321 --source-lang en --target-lang es --engine "pi \$(touch $TMP_ROOT/PWN)" --whisper-model base </dev/null >/dev/null 2>&1 || fail "valid reconfigure"
[ ! -e "$TMP_ROOT/PWN" ] || fail "ENGINE executed while saving"
# Loading the config (bare launch stops at missing Electron before any backend)
gs_in "$H" </dev/null >/dev/null 2>&1 || true
[ ! -e "$TMP_ROOT/PWN" ] || fail "ENGINE executed on load"
assert_mode "$H/.config/gs-transcriptor" 700 "config dir"; assert_mode "$ENV" 600 "install.env"
before=$(cat "$ENV")
bad() {
	set +e; gs_in "$H" --reconfigure "$@" </dev/null >/dev/null 2>"$TMP_ROOT/err"; rc=$?; set -e
	[ "$rc" -eq 2 ] || fail "reconfigure $* expected exit 2, got $rc"
	[ -s "$TMP_ROOT/err" ] || fail "reconfigure $* printed no error"
	assert_eq "$(cat "$ENV")" "$before" "config changed after reconfigure $*"
}
bad --mode foo; bad --gpu maybe; bad --port 0; bad --port 65536; bad --source-lang fr
bad --target-lang fr; bad --whisper-model large; bad --engine ""; bad --engine; bad --bogus
Hf=$(new_home fresh); install_home "$Hf"
set +e; HOME="$Hf" XDG_CONFIG_HOME="$Hf/.config" "$Hf/.local/bin/gs-transcriptor" --reconfigure --mode foo </dev/null >/dev/null 2>&1; rc=$?; set -e
[ "$rc" -ne 0 ] && [ ! -e "$Hf/.config" ] || fail "invalid fresh reconfigure wrote config"
pass "reconfigure validation, perms, ENGINE injection"

# S3: uninstall non-TTY keeps config; --purge removes it and nothing else
H=$(new_home unkeep); install_home "$H"
gs_in "$H" --reconfigure --mode daemon </dev/null >/dev/null 2>&1
mkdir -p "$H/.config/gs-dot" "$H/.config/other"
printf 'secret\n' >"$H/.config/gs-dot/token"
printf 'x\n' >"$H/.config/other/keep"
gs_in "$H" --uninstall </dev/null >/dev/null 2>&1 || fail "uninstall non-TTY"
[ -d "$H/.config/gs-transcriptor" ] && [ -f "$H/.config/gs-dot/token" ] || fail "non-TTY uninstall removed config"
[ -f "$H/.config/other/keep" ] || fail "uninstall removed unrelated config"
install_home "$H" || fail "reinstall before purge"
gs_in "$H" --uninstall --purge </dev/null >/dev/null 2>&1 || fail "uninstall --purge"
[ ! -e "$H/.config/gs-transcriptor" ] || fail "uninstall --purge left config"
[ ! -e "$H/.config/gs-dot" ] || fail "uninstall --purge left the daemon data dir"
[ -f "$H/.config/other/keep" ] || fail "uninstall --purge removed unrelated config"
pass "uninstall keeps/purges config only"

# S3: uninstall must NOT delete a regular file at BIN_DIR/gs-transcriptor not owned by gs-transcriptor
H=$(new_home regfile); install_home "$H"
gs_in "$H" --reconfigure --mode daemon </dev/null >/dev/null 2>&1
rm "$H/.local/bin/gs-transcriptor"; printf 'user file\n' >"$H/.local/bin/gs-transcriptor"
HOME="$H" XDG_CONFIG_HOME="$H/.config" "$H/.local/share/gs-transcriptor/app/bin/gs-transcriptor" --uninstall --purge >/dev/null 2>&1 || fail "uninstall with regular file"
[ -f "$H/.local/bin/gs-transcriptor" ] || fail "uninstall deleted a user's regular file at BIN_DIR/gs-transcriptor"
assert_eq "$(cat "$H/.local/bin/gs-transcriptor")" "user file" "regular file content"
pass "uninstall preserves non-owned regular file"

# S2: interrupted install leaves previous app intact
H=$(new_home intr); install_home "$H"; printf 'v1\n' >"$H/.local/share/gs-transcriptor/app/MARKER"
REAL_TAR=$(command -v tar); WRAP="$TMP_ROOT/wrap"; mkdir -p "$WRAP"
cat >"$WRAP/tar" <<WEOF
#!/bin/sh
case " \$* " in *" -cf "*) kill -TERM "\$PPID" 2>/dev/null || true ;; esac
exec "$REAL_TAR" "\$@"
WEOF
chmod +x "$WRAP/tar"
HOME="$H" XDG_CONFIG_HOME="$H/.config" PATH="$WRAP:$PATH" GS_TRANSCRIPTOR_SOURCE="$ROOT" sh "$ROOT/install.sh" >/dev/null 2>&1 || true
[ -f "$H/.local/share/gs-transcriptor/app/MARKER" ] && [ -x "$H/.local/share/gs-transcriptor/app/bin/gs-transcriptor" ] || fail "interrupted install lost previous app"
install_home "$H" || fail "reinstall after interruption"
pass "interrupted install preserves previous app"

# S2: dash install when dash is available
if command -v dash >/dev/null 2>&1; then
	H=$(new_home dash)
	HOME="$H" XDG_CONFIG_HOME="$H/.config" GS_TRANSCRIPTOR_SOURCE="$ROOT" dash "$ROOT/install.sh" >/dev/null 2>&1 || fail "dash install"
	[ -L "$H/.local/bin/gs-transcriptor" ] && [ -x "$H/.local/share/gs-transcriptor/app/bin/gs-transcriptor" ] || fail "dash install layout"
	pass "dash install"
fi

# S3: git install update uses git pull --ff-only
if command -v git >/dev/null 2>&1; then
	R="$TMP_ROOT/repo"; mkdir -p "$R"; cp "$ROOT/install.sh" "$R/"; cp -R "$ROOT/bin" "$ROOT/lib" "$R/"
	printf 'v1\n' >"$R/REPO_MARKER"
	(cd "$R" && git init -q -b main && git -c user.email=a@b -c user.name=t add -A && git -c user.email=a@b -c user.name=t commit -q -m v1)
	H=$(new_home git)
	HOME="$H" XDG_CONFIG_HOME="$H/.config" GS_TRANSCRIPTOR_REPO="$R" GS_TRANSCRIPTOR_REF=main sh "$ROOT/install.sh" >/dev/null 2>&1 || fail "git install"
	printf 'v2\n' >"$R/REPO_MARKER"
	(cd "$R" && git -c user.email=a@b -c user.name=t add -A && git -c user.email=a@b -c user.name=t commit -q -m v2)
	gs_in "$H" --update >/dev/null 2>&1 || fail "git update"
	assert_eq "$(cat "$H/.local/share/gs-transcriptor/app/REPO_MARKER")" "v2" "git update marker"
	pass "git update"
fi

# S3: --port rejects leading zeros and overlong numbers without shell noise
H=$(new_home port); install_home "$H"
for p in 080 99999999999999999999; do
	set +e; gs_in "$H" --reconfigure --mode daemon --port "$p" </dev/null >/dev/null 2>"$TMP_ROOT/err"; rc=$?; set -e
	[ "$rc" -eq 2 ] || fail "port $p expected exit 2, got $rc"
	if grep -q "Illegal number" "$TMP_ROOT/err"; then fail "port $p leaked a shell error"; fi
done
pass "port validation"

# S2: the installer never overwrites a user's own regular file at BIN_DIR/gs-transcriptor
H=$(new_home owned); mkdir -p "$H/.local/bin"; printf 'mine\n' >"$H/.local/bin/gs-transcriptor"
set +e; HOME="$H" XDG_CONFIG_HOME="$H/.config" GS_TRANSCRIPTOR_SOURCE="$ROOT" sh "$ROOT/install.sh" >/dev/null 2>&1; rc=$?; set -e
[ "$rc" -ne 0 ] || fail "install over a user file should fail"
assert_eq "$(cat "$H/.local/bin/gs-transcriptor")" "mine" "user file kept by install"
pass "install keeps a user's own gs-transcriptor file"

printf 'all regression tests passed\n'
