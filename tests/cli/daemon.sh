#!/bin/sh
# Daemon mode tests for gs-transcriptor (T2, S2). POSIX sh, no external runner.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
unset XDG_CONFIG_HOME XDG_DATA_HOME GS_TRANSCRIPTOR_HOME GS_TRANSCRIPTOR_BIN_DIR GS_TRANSCRIPTOR_REPO GS_TRANSCRIPTOR_REF GS_TRANSCRIPTOR_SKIP_NPM || true
GS_TRANSCRIPTOR_SKIP_NPM=1
export GS_TRANSCRIPTOR_SKIP_NPM
TMP_ROOT=$(mktemp -d -t gs-transcriptor-daemon-tests.XXXXXX)
STUB_BIN="$TMP_ROOT/stub-bin"
STRAY_PID=""

cleanup() {
	if [ -n "${STRAY_PID:-}" ]; then
		kill "$STRAY_PID" 2>/dev/null || true
	fi
	if [ -d "$TMP_ROOT" ]; then
		rm -rf "$TMP_ROOT"
	fi
}
trap cleanup 0 1 2 15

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
assert_file_contains() {
	[ -f "$1" ] || fail "$3: missing file $1"
	if ! grep -F -- "$2" "$1" >/dev/null 2>&1; then
		fail "$3: $1 does not contain [$2]"
	fi
}
assert_file_absent() {
	[ ! -e "$1" ] || fail "$2: unexpected file $1"
}
assert_line() {
	if ! grep -Fx -- "$2" "$1" >/dev/null 2>&1; then
		fail "$3: $1 does not have line [$2]"
	fi
}
assert_no_line_prefix() {
	if grep -E -- "^$2" "$1" >/dev/null 2>&1; then
		fail "$3: $1 unexpectedly has line starting with [$2]"
	fi
}
assert_key_absent() {
	if [ -f "$1" ] && grep -F -- "$2" "$1" >/dev/null 2>&1; then
		fail "$3: access key leaked in $1"
	fi
}
count_matches() {
	if [ ! -f "$2" ]; then
		printf '0\n'
		return 0
	fi
	grep -c -- "$1" "$2" 2>/dev/null || true
}

new_home() {
	h="$TMP_ROOT/home.$1"
	mkdir -p "$h"
	printf '%s' "$h"
}
run_install() {
	HOME="$1" GS_TRANSCRIPTOR_SOURCE="$ROOT" sh "$ROOT/install.sh" 2>&1
}

reset_scenario() {
	TEST_OS=Linux
	TEST_SYSTEMCTL=ok
	TEST_SYSTEMCTL_DISABLE=ok
	TEST_NVIDIA=ok
	TEST_PYTHON_OLD=0
	TEST_ELECTRON_EXIT=0
}

run_gs() {
	home=$1
	shift
	HOME="$home" \
	PATH="$STUB_BIN:${STUB_PATH_BASE:-$PATH}" \
	STUB_LOG="$home/stub.log" \
	STUB_ELECTRON_LOG="$home/electron.log" \
	STUB_ELECTRON_EXIT="${TEST_ELECTRON_EXIT:-0}" \
	STUB_OS="${TEST_OS:-Linux}" \
	STUB_SYSTEMCTL="${TEST_SYSTEMCTL:-ok}" \
	STUB_SYSTEMCTL_DISABLE="${TEST_SYSTEMCTL_DISABLE:-ok}" \
	STUB_NVIDIA="${TEST_NVIDIA:-ok}" \
	STUB_PYTHON_OLD="${TEST_PYTHON_OLD:-0}" \
	GS_TRANSCRIPTOR_HEALTH_TIMEOUT=5 \
	"$home/.local/bin/gs-transcriptor" "$@"
}

install_electron_stub() {
	home=$1
	edir="$home/.local/share/gs-transcriptor/app/desktop/node_modules/.bin"
	mkdir -p "$edir"
	cat >"$edir/electron" <<'EOF'
#!/bin/sh
{
	printf 'cwd=%s\n' "$(pwd)"
	printf 'argv=%s\n' "$*"
	env | sort
} >"${STUB_ELECTRON_LOG:?}"
printf 'electron %s\n' "$*" >>"${STUB_LOG:-/dev/null}"
exit "${STUB_ELECTRON_EXIT:-0}"
EOF
	chmod +x "$edir/electron"
}

make_stubs() {
	mkdir -p "$STUB_BIN"

	cat >"$STUB_BIN/uname" <<'EOF'
#!/bin/sh
printf '%s\n' "${STUB_OS:-Linux}"
EOF
	chmod +x "$STUB_BIN/uname"

	cat >"$STUB_BIN/nvidia-smi" <<'EOF'
#!/bin/sh
printf 'nvidia-smi %s\n' "$*" >>"${STUB_LOG:-/dev/null}"
[ "${STUB_NVIDIA:-ok}" = ok ] || exit 1
printf 'GPU 0: Stub\n'
exit 0
EOF
	chmod +x "$STUB_BIN/nvidia-smi"

	cat >"$STUB_BIN/systemctl" <<'EOF'
#!/bin/sh
printf 'systemctl %s\n' "$*" >>"${STUB_LOG:-/dev/null}"
[ "${STUB_SYSTEMCTL:-ok}" = ok ] || exit 1
case " $* " in
  *" disable "*) [ "${STUB_SYSTEMCTL_DISABLE:-ok}" = ok ] || exit 1 ;;
esac
exit 0
EOF
	chmod +x "$STUB_BIN/systemctl"

	cat >"$STUB_BIN/launchctl" <<'EOF'
#!/bin/sh
printf 'launchctl %s\n' "$*" >>"${STUB_LOG:-/dev/null}"
exit 0
EOF
	chmod +x "$STUB_BIN/launchctl"

	cat >"$STUB_BIN/python3" <<'EOF'
#!/bin/sh
printf 'python3 %s\n' "$*" >>"${STUB_LOG:-/dev/null}"
case "${1:-}" in
  -c)
    [ "${STUB_PYTHON_OLD:-0}" = 1 ] && exit 1
    exit 0 ;;
  --version)
    printf 'Python 3.12.0\n'
    exit 0 ;;
  -m)
    if [ "${2:-}" = venv ]; then
      vdir=${3:?}
      mkdir -p "$vdir/bin"
      cat >"$vdir/bin/python" <<'PY'
#!/bin/sh
printf 'venv-python %s\n' "$*" >>"${STUB_LOG:-/dev/null}"
exit 0
PY
      chmod +x "$vdir/bin/python"
      cat >"$vdir/bin/pip" <<'PIP'
#!/bin/sh
printf 'pip %s\n' "$*" >>"${STUB_LOG:-/dev/null}"
exit 0
PIP
      chmod +x "$vdir/bin/pip"
      exit 0
    fi ;;
esac
exit 0
EOF
	chmod +x "$STUB_BIN/python3"
}

make_stubs
reset_scenario

# --- Linux daemon launch: venv, daemon.env, Electron spawn env, no service ---
H=$(new_home linux-launch)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode daemon --gpu off --port 4321 --source-lang en --target-lang es --engine pi --whisper-model base </dev/null >/dev/null 2>&1 || fail "reconfigure failed"
install_electron_stub "$H"
SECRET="super-secret-token-linux-123"
mkdir -p "$H/.config/gs-dot"
printf '%s\n' "$SECRET" >"$H/.config/gs-dot/token"
chmod 600 "$H/.config/gs-dot/token"

if ! out=$(run_gs "$H" </dev/null 2>"$TMP_ROOT/err"); then
	fail "bare launcher exited non-zero: $out $(cat "$TMP_ROOT/err")"
fi
ENVFILE="$H/.config/gs-transcriptor/daemon.env"
[ -f "$ENVFILE" ] || fail "launch did not write daemon.env"
assert_mode "$ENVFILE" 600 "daemon.env"
assert_mode "$H/.config/gs-transcriptor" 700 "config dir"
expected_env=$(cat <<EOC
GS_DOT_HOST=127.0.0.1
GS_DOT_PORT=4321
WHISPER_MODEL=base
WHISPER_DEVICE=cpu
TRANSLATOR_CMD=pi
GS_DOT_CONFIG_DIR=$H/.config/gs-dot
EOC
)
assert_eq "$(cat "$ENVFILE")" "$expected_env" "daemon.env content"
pass "daemon.env has exact keys and 0600"

VENV="$H/.local/share/gs-transcriptor/venv"
[ -x "$VENV/bin/python" ] || fail "launch did not create the venv"
[ -f "$VENV/.gs-transcriptor-deps" ] || fail "launch did not store the requirements hash"
assert_eq "$(count_matches 'pip install -q -r .*backend/requirements.txt$' "$H/stub.log")" "1" "CPU requirements installed"
assert_eq "$(count_matches 'requirements-gpu.txt' "$H/stub.log")" "0" "GPU requirements not installed when GPU=off"
assert_file_absent "$H/.config/systemd/user/gs-transcriptor.service" "daemon launch wrote a systemd unit"
assert_file_absent "$H/Library/LaunchAgents/com.ancientgear.gs-transcriptor.plist" "daemon launch wrote a launchd plist"
assert_not_contains "$(cat "$H/stub.log")" "systemctl" "daemon launch must not use systemctl"
assert_not_contains "$(cat "$H/stub.log")" "launchctl" "daemon launch must not use launchctl"
pass "venv, CPU requirements and stamp created without any service unit"

ELOG="$H/electron.log"
[ -f "$ELOG" ] || fail "launch did not run Electron"
assert_line "$ELOG" "cwd=$H/.local/share/gs-transcriptor/app/desktop" "Electron cwd"
assert_line "$ELOG" "argv=." "Electron argv"
assert_line "$ELOG" "GS_DOT_PYTHON=$VENV/bin/python" "Electron GS_DOT_PYTHON"
assert_line "$ELOG" "GS_DOT_PORT=4321" "Electron GS_DOT_PORT"
assert_line "$ELOG" "GS_DOT_CONFIG_DIR=$H/.config/gs-dot" "Electron GS_DOT_CONFIG_DIR"
assert_line "$ELOG" "WHISPER_MODEL=base" "Electron WHISPER_MODEL"
assert_line "$ELOG" "WHISPER_DEVICE=cpu" "Electron WHISPER_DEVICE"
assert_line "$ELOG" "TRANSLATOR_CMD=pi" "Electron TRANSLATOR_CMD"
assert_no_line_prefix "$ELOG" "GS_DOT_URL=" "daemon mode must not set GS_DOT_URL"
assert_no_line_prefix "$ELOG" "GS_DOT_TOKEN_FILE=" "daemon mode must not set GS_DOT_TOKEN_FILE"
assert_no_line_prefix "$ELOG" "TRANSLATOR=" "daemon mode with engine pi must not set TRANSLATOR"
pass "Electron runs in the installed desktop dir with the daemon env exported for spawn mode"

assert_not_contains "$out" "$SECRET" "launch stdout"
assert_not_contains "$(cat "$TMP_ROOT/err")" "$SECRET" "launch stderr"
for f in "$ENVFILE" "$ELOG" "$H/stub.log" "$H/.config/gs-transcriptor/install.env"; do
	assert_key_absent "$f" "$SECRET" "daemon launch"
done
pass "access key never appears in output or written files"

# Idempotent second launch does not reinstall unchanged requirements.
pip_before=$(count_matches 'pip install -q -r .*backend/requirements.txt$' "$H/stub.log")
if ! run_gs "$H" </dev/null >/dev/null 2>&1; then
	fail "second launch exited non-zero"
fi
assert_eq "$(count_matches 'pip install -q -r .*backend/requirements.txt$' "$H/stub.log")" "$pip_before" "second launch must not reinstall unchanged requirements"
pass "second launch reuses the venv and daemon.env"

stamp_before=$(cat "$VENV/.gs-transcriptor-deps")
printf '\n# changed requirement marker\n' >>"$H/.local/share/gs-transcriptor/app/backend/requirements.txt"
if ! run_gs "$H" </dev/null >/dev/null 2>&1; then
	fail "launch after requirements change exited non-zero"
fi
assert_eq "$(count_matches 'pip install -q -r .*backend/requirements.txt$' "$H/stub.log")" "$((pip_before + 1))" "changed requirements install again"
stamp_after=$(cat "$VENV/.gs-transcriptor-deps")
[ "$stamp_before" != "$stamp_after" ] || fail "requirements hash was not updated"
pass "requirements hash updates the venv when the app requirements change"

# --- GPU=on + ENGINE=none: CUDA wheels and TRANSLATOR=none -------------------
reset_scenario
TEST_NVIDIA=ok
H=$(new_home gpu-engine-none)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode daemon --gpu on --port 4472 --engine none --whisper-model small </dev/null >/dev/null 2>&1 || fail "reconfigure failed"
install_electron_stub "$H"
if ! out=$(run_gs "$H" </dev/null 2>"$TMP_ROOT/err"); then
	fail "GPU=on launch exited non-zero: $out $(cat "$TMP_ROOT/err")"
fi
ENVFILE="$H/.config/gs-transcriptor/daemon.env"
expected_env=$(cat <<EOC
GS_DOT_HOST=127.0.0.1
GS_DOT_PORT=4472
WHISPER_MODEL=small
WHISPER_DEVICE=cuda
TRANSLATOR=none
GS_DOT_CONFIG_DIR=$H/.config/gs-dot
EOC
)
assert_eq "$(cat "$ENVFILE")" "$expected_env" "daemon.env with GPU=on and ENGINE=none"
assert_eq "$(count_matches 'pip install -q -r .*backend/requirements-gpu.txt$' "$H/stub.log")" "1" "GPU requirements installed when GPU=on"
ELOG="$H/electron.log"
assert_line "$ELOG" "TRANSLATOR=none" "Electron TRANSLATOR=none"
assert_no_line_prefix "$ELOG" "TRANSLATOR_CMD=" "ENGINE=none must not set TRANSLATOR_CMD"
pass "GPU=on installs GPU requirements and exports TRANSLATOR=none"

# --- GPU=auto on Linux: working nvidia-smi selects CUDA, failing one CPU -----
reset_scenario
TEST_NVIDIA=ok
H=$(new_home gpu-auto)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode daemon --gpu auto --port 4475 --engine pi --whisper-model base </dev/null >/dev/null 2>&1
install_electron_stub "$H"
run_gs "$H" </dev/null >/dev/null 2>&1 || fail "gpu auto start exited non-zero"
assert_file_contains "$H/.config/gs-transcriptor/daemon.env" "WHISPER_DEVICE=cuda" "auto GPU with working nvidia-smi"
assert_eq "$(count_matches 'pip install -q -r .*backend/requirements-gpu.txt$' "$H/stub.log")" "1" "auto GPU requirements installed"
pass "GPU=auto on Linux installs GPU requirements when nvidia-smi works"

reset_scenario
TEST_NVIDIA=fail
H=$(new_home gpu-auto-fail)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode daemon --gpu auto --port 4476 --engine pi --whisper-model base </dev/null >/dev/null 2>&1
install_electron_stub "$H"
run_gs "$H" </dev/null >/dev/null 2>&1 || fail "gpu auto fail start exited non-zero"
assert_file_contains "$H/.config/gs-transcriptor/daemon.env" "WHISPER_DEVICE=cpu" "auto GPU without nvidia-smi"
assert_eq "$(count_matches 'requirements-gpu.txt' "$H/stub.log")" "0" "no GPU requirements when nvidia-smi fails"
pass "GPU=auto on Linux stays CPU when nvidia-smi fails"

# --- macOS: always CPU even with --gpu on and never GPU wheels ---------------
reset_scenario
TEST_OS=Darwin
TEST_NVIDIA=ok
H=$(new_home macos)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode daemon --gpu on --port 4473 --engine pi --whisper-model base </dev/null >/dev/null 2>&1
install_electron_stub "$H"
if ! out=$(run_gs "$H" </dev/null 2>"$TMP_ROOT/err"); then
	fail "macOS launch exited non-zero: $out $(cat "$TMP_ROOT/err")"
fi
assert_file_contains "$H/.config/gs-transcriptor/daemon.env" "WHISPER_DEVICE=cpu" "macOS daemon.env is CPU even with --gpu on"
assert_contains "$(cat "$TMP_ROOT/err")" "GPU no disponible en Darwin" "macOS GPU notice"
assert_file_absent "$H/Library/LaunchAgents/com.ancientgear.gs-transcriptor.plist" "macOS launch wrote a launchd plist"
assert_file_absent "$H/.config/systemd/user/gs-transcriptor.service" "macOS wrote a systemd unit"
assert_eq "$(count_matches 'requirements-gpu.txt' "$H/stub.log")" "0" "macOS must never install GPU wheels"
assert_not_contains "$(cat "$H/stub.log")" "launchctl" "macOS launch must not use launchctl"
ELOG="$H/electron.log"
assert_line "$ELOG" "GS_DOT_PYTHON=$H/.local/share/gs-transcriptor/venv/bin/python" "macOS Electron GS_DOT_PYTHON"
assert_line "$ELOG" "GS_DOT_PORT=4473" "macOS Electron GS_DOT_PORT"
pass "macOS stays CPU, requires no launchd plist and launches Electron with the host venv"

# --- Python version requirement ----------------------------------------------
reset_scenario
TEST_PYTHON_OLD=1
H=$(new_home python)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode daemon --gpu off --port 4477 --engine pi --whisper-model base </dev/null >/dev/null 2>&1
install_electron_stub "$H"
set +e
out=$(run_gs "$H" </dev/null 2>&1)
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "old python3 should exit non-zero"
assert_contains "$out" "Python 3.10" "old python3 Spanish error"
[ ! -d "$H/.local/share/gs-transcriptor/venv" ] || fail "old python3 should not create a venv"
[ ! -e "$H/electron.log" ] || fail "old python3 must not run Electron"
pass "old python3 fails with a clear Spanish error before starting anything"

reset_scenario
H=$(new_home no-python)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode daemon --gpu off --port 4488 --engine pi --whisper-model base </dev/null >/dev/null 2>&1
install_electron_stub "$H"
MINBIN="$TMP_ROOT/minbin"
mkdir -p "$MINBIN"
ln -s "$(command -v dirname)" "$MINBIN/dirname"
ln -s "$(command -v readlink)" "$MINBIN/readlink"
set +e
out=$(HOME="$H" PATH="$MINBIN" "$H/.local/bin/gs-transcriptor" </dev/null 2>&1)
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "missing python3 should exit non-zero"
assert_contains "$out" "falta python3" "missing python3 Spanish error"
[ ! -d "$H/.local/share/gs-transcriptor/venv" ] || fail "missing python3 should not create a venv"
[ ! -e "$H/electron.log" ] || fail "missing python3 must not run Electron"
pass "missing python3 fails with a clear Spanish error before starting anything"

# --- HOME with spaces: daemon.env quoting and exported values ---------------
reset_scenario
H="$TMP_ROOT/home with spaces"
mkdir -p "$H"
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode daemon --gpu off --port 4480 --engine pi --whisper-model base </dev/null >/dev/null 2>&1
install_electron_stub "$H"
run_gs "$H" </dev/null >/dev/null 2>&1 || fail "launch with space in HOME failed"
assert_file_contains "$H/.config/gs-transcriptor/daemon.env" "GS_DOT_CONFIG_DIR='$H/.config/gs-dot'" "daemon.env quoted path with spaces"
ELOG="$H/electron.log"
assert_line "$ELOG" "cwd=$H/.local/share/gs-transcriptor/app/desktop" "Electron cwd with spaces"
assert_line "$ELOG" "GS_DOT_PYTHON=$H/.local/share/gs-transcriptor/venv/bin/python" "Electron GS_DOT_PYTHON with spaces"
assert_line "$ELOG" "GS_DOT_CONFIG_DIR=$H/.config/gs-dot" "Electron GS_DOT_CONFIG_DIR with spaces"
pass "HOME with spaces survives daemon.env quoting and Electron env export"

# --- launch retires a leftover v0.2.0 service before opening the app ---------
# (an upgrade without --uninstall: the old unit keeps the port with a daemon
# whose app dir is gone, and the new app rightly refuses to attach to it)
reset_scenario
H=$(new_home launch-legacy-unit)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode daemon --gpu off --port 4482 --engine pi --whisper-model base </dev/null >/dev/null 2>&1
install_electron_stub "$H"
mkdir -p "$H/.config/systemd/user"
printf '[Unit]\nDescription=old v0.2.0\n' >"$H/.config/systemd/user/gs-transcriptor.service"
out=$(run_gs "$H" </dev/null 2>&1) || fail "launch with a leftover v0.2.0 unit failed: $out"
assert_file_absent "$H/.config/systemd/user/gs-transcriptor.service" "launch left the v0.2.0 systemd unit"
assert_file_contains "$H/stub.log" "systemctl --user disable --now gs-transcriptor.service" "launch disables the v0.2.0 unit"
assert_contains "$out" "servicio de la v0.2.0" "launch explains the retired service"
[ -d "$H/.local/share/gs-transcriptor/venv" ] || fail "retiring the old service removed the venv"
pass "launch retires a leftover v0.2.0 systemd unit before opening the app"
mkdir -p "$H/.local/share/gs-transcriptor/run"; printf '999999\n' >"$H/.local/share/gs-transcriptor/run/daemon.pid"
run_gs "$H" </dev/null >/dev/null 2>&1 || fail "launch with a v0.2.0 pid file failed"
assert_file_absent "$H/.local/share/gs-transcriptor/run/daemon.pid" "launch left the v0.2.0 pid file"
out=$(run_gs "$H" </dev/null 2>&1) || fail "launch after retiring failed: $out"
assert_not_contains "$out" "servicio de la v0.2.0" "a retired service is not reported again"
pass "launch removes a v0.2.0 pid file once"

# --- uninstall --purge cleans up a leftover v0.2.0 systemd unit -------------
reset_scenario
H=$(new_home uninstall-unit)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode daemon --gpu off --port 4479 --engine pi --whisper-model base </dev/null >/dev/null 2>&1
install_electron_stub "$H"
SECRET="unit-secret-token"
mkdir -p "$H/.config/gs-dot" "$H/.config/systemd/user"
printf '%s\n' "$SECRET" >"$H/.config/gs-dot/token"
run_gs "$H" </dev/null >/dev/null 2>&1 || fail "launch before uninstall failed"
printf '[Unit]\nDescription=old v0.2.0\n' >"$H/.config/systemd/user/gs-transcriptor.service"
UNIT="$H/.config/systemd/user/gs-transcriptor.service"
if ! out=$(run_gs "$H" --uninstall --purge 2>&1); then
	fail "--uninstall --purge with leftover unit exited non-zero: $out"
fi
assert_file_absent "$UNIT" "uninstall --purge left the v0.2.0 systemd unit"
assert_file_contains "$H/stub.log" "systemctl --user disable --now gs-transcriptor.service" "uninstall disables leftover unit"
assert_file_contains "$H/stub.log" "systemctl --user daemon-reload" "uninstall reloads systemd after removing unit"
[ ! -e "$H/.local/share/gs-transcriptor" ] || fail "uninstall --purge left the app/home dir"
[ ! -e "$H/.config/gs-transcriptor" ] || fail "uninstall --purge left the config dir"
[ ! -e "$H/.config/gs-dot" ] || fail "uninstall --purge left the daemon data dir"
assert_contains "$out" "clave de acceso" "uninstall mentions the access key"
assert_contains "$out" "desinstalado" "uninstall output"
assert_not_contains "$out" "$SECRET" "uninstall output"
assert_not_contains "$out" "servicio de la v0.2.0" "uninstall has no launch notice"
pass "uninstall --purge removes a leftover v0.2.0 systemd unit and everything else"

# --- uninstall fails cleanly and keeps files when the old unit cannot stop ---
reset_scenario
H=$(new_home uninstall-fail)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode daemon --gpu off --port 4481 --engine pi --whisper-model base </dev/null >/dev/null 2>&1
install_electron_stub "$H"
mkdir -p "$H/.config/gs-dot" "$H/.config/systemd/user"
printf 'fail-secret\n' >"$H/.config/gs-dot/token"
run_gs "$H" </dev/null >/dev/null 2>&1 || fail "launch before remove failure failed"
# the old unit appears after the launch (a launch retires it, see above)
printf '[Unit]\nDescription=old v0.2.0\n' >"$H/.config/systemd/user/gs-transcriptor.service"
UNIT="$H/.config/systemd/user/gs-transcriptor.service"
VENV="$H/.local/share/gs-transcriptor/venv"
for mode in disable manager; do
	reset_scenario
	if [ "$mode" = disable ]; then TEST_SYSTEMCTL_DISABLE=fail; else TEST_SYSTEMCTL=fail; fi
	set +e
	out=$(run_gs "$H" --uninstall --purge 2>&1)
	rc=$?
	set -e
	[ "$rc" -ne 0 ] || fail "uninstall with $mode failure must exit non-zero: $out"
	assert_contains "$out" "no pude" "uninstall $mode failure message"
	[ -f "$UNIT" ] && [ -d "$VENV" ] && [ -d "$H/.local/share/gs-transcriptor/app" ] && [ -d "$H/.config/gs-transcriptor" ] && [ -d "$H/.config/gs-dot" ] || fail "uninstall with $mode failure deleted service, runtime, app or config"
done
reset_scenario
run_gs "$H" --uninstall --purge >/dev/null 2>&1 || fail "retry uninstall after failures"
[ ! -e "$H/.local/share/gs-transcriptor" ] && [ ! -e "$H/.config/gs-transcriptor" ] && [ ! -e "$H/.config/gs-dot" ] || fail "retry uninstall left files"
pass "uninstall keeps service/runtime/app on unit removal failure, then retry succeeds"

# --- uninstall --purge cleans up a leftover v0.2.0 launchd plist (macOS) -----
reset_scenario
TEST_OS=Darwin
H=$(new_home uninstall-plist)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode daemon --gpu off --port 4482 --engine pi --whisper-model base </dev/null >/dev/null 2>&1
mkdir -p "$H/Library/LaunchAgents" "$H/.config/gs-dot"
printf 'plist-secret\n' >"$H/.config/gs-dot/token"
PLIST="$H/Library/LaunchAgents/com.ancientgear.gs-transcriptor.plist"
printf '<plist/>\n' >"$PLIST"
if ! out=$(run_gs "$H" --uninstall --purge 2>&1); then
	fail "macOS uninstall --purge exited non-zero: $out"
fi
assert_file_absent "$PLIST" "macOS uninstall left the v0.2.0 plist"
assert_file_contains "$H/stub.log" "launchctl bootout gui/$(id -u)/com.ancientgear.gs-transcriptor" "macOS uninstall boots out the old agent"
[ ! -e "$H/.local/share/gs-transcriptor" ] || fail "macOS uninstall left the app/home dir"
[ ! -e "$H/.config/gs-transcriptor" ] || fail "macOS uninstall left the config dir"
[ ! -e "$H/.config/gs-dot" ] || fail "macOS uninstall left the daemon data dir"
assert_not_contains "$out" "plist-secret" "macOS uninstall output"
pass "macOS uninstall --purge removes a leftover v0.2.0 launchd plist"

# --- R3-002: --uninstall refuses while this install's app is running ---------
reset_scenario
H=$(new_home uninstall-running)
run_install "$H" >/dev/null
ln -s "$(command -v sleep)" "$H/.local/share/gs-transcriptor/app/desktop/electron"
"$H/.local/share/gs-transcriptor/app/desktop/electron" 30 &
STRAY_PID=$!
if run_gs "$H" --uninstall >"$TMP_ROOT/out" 2>"$TMP_ROOT/err"; then
	fail "uninstall while the app runs should fail"
fi
assert_contains "$(cat "$TMP_ROOT/err")" "cerrá la app" "uninstall running-app message"
[ -d "$H/.local/share/gs-transcriptor/app" ] || fail "uninstall removed files while the app ran"
kill "$STRAY_PID" 2>/dev/null || true
wait "$STRAY_PID" 2>/dev/null || true
STRAY_PID=""
pass "--uninstall refuses while the installed app still runs and removes nothing"

# --- stale nohup pid file never targets an unrelated process ----------------
reset_scenario
H=$(new_home stale-pid)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode daemon --gpu off --port 4483 --engine pi --whisper-model base </dev/null >/dev/null 2>&1
mkdir -p "$H/.local/share/gs-transcriptor/run"
sleep 20 &
STRAY_PID=$!
printf '%s\n' "$STRAY_PID" >"$H/.local/share/gs-transcriptor/run/daemon.pid"
run_gs "$H" --uninstall --purge >/dev/null 2>&1 || fail "uninstall with stale pid failed"
kill -0 "$STRAY_PID" 2>/dev/null || fail "uninstall signaled an unrelated pid from a stale pid file"
kill "$STRAY_PID" 2>/dev/null || true
STRAY_PID=""
[ ! -e "$H/.local/share/gs-transcriptor" ] || fail "uninstall --purge left files with stale pid"
pass "stale pid file never targets an unrelated process during uninstall"


# --- T5: local Pi engine path and private daemon env (S7) ------------------
reset_scenario
H=$(new_home t5-local-pi)
run_install "$H" >/dev/null
ENGINE_DIR="$H/.local/share/gs-transcriptor/engine"
mkdir -p "$ENGINE_DIR/node_modules/.bin" "$ENGINE_DIR/node_modules/@earendil-works/pi-coding-agent"
printf '#!/bin/sh\nexit 0\n' >"$ENGINE_DIR/node_modules/.bin/pi"
chmod +x "$ENGINE_DIR/node_modules/.bin/pi"
# No gentle-shell on this PATH: the wizard/default engine is the local pi binary.
if ! out=$(STUB_PATH_BASE="/usr/bin:/bin" run_gs "$H" --reconfigure --mode daemon --gpu off --port 4521 --whisper-model base </dev/null 2>"$TMP_ROOT/err"); then
	fail "local pi reconfigure failed: $out $(cat "$TMP_ROOT/err")"
fi
assert_file_contains "$H/.config/gs-transcriptor/install.env" "ENGINE=$ENGINE_DIR/node_modules/.bin/pi" "default ENGINE is the local pi path"
install_electron_stub "$H"
if ! out=$(STUB_PATH_BASE="/usr/bin:/bin" run_gs "$H" </dev/null 2>"$TMP_ROOT/err"); then
	fail "local pi launch failed: $out $(cat "$TMP_ROOT/err")"
fi
ENVFILE="$H/.config/gs-transcriptor/daemon.env"
expected_env=$(cat <<EOC
GS_DOT_HOST=127.0.0.1
GS_DOT_PORT=4521
WHISPER_MODEL=base
WHISPER_DEVICE=cpu
TRANSLATOR_CMD=$ENGINE_DIR/node_modules/.bin/pi
GS_DOT_ENGINE_HOME=$ENGINE_DIR/home
GS_DOT_PI_SDK=$ENGINE_DIR/node_modules/@earendil-works/pi-coding-agent
GS_DOT_CONFIG_DIR=$H/.config/gs-dot
EOC
)
assert_eq "$(cat "$ENVFILE")" "$expected_env" "daemon.env for local pi"
assert_mode "$ENGINE_DIR/home" 700 "local engine home"
ELOG="$H/electron.log"
assert_line "$ELOG" "TRANSLATOR_CMD=$ENGINE_DIR/node_modules/.bin/pi" "Electron local TRANSLATOR_CMD"
assert_line "$ELOG" "GS_DOT_ENGINE_HOME=$ENGINE_DIR/home" "Electron GS_DOT_ENGINE_HOME"
assert_line "$ELOG" "GS_DOT_PI_SDK=$ENGINE_DIR/node_modules/@earendil-works/pi-coding-agent" "Electron GS_DOT_PI_SDK"
assert_no_line_prefix "$ELOG" "TRANSLATOR=" "local pi must not set TRANSLATOR"
pass "local pi default engine sets private 0700 engine home and SDK env for Cuentas"

# --- T5: gentle-shell keeps today's host env even if local pi exists --------
reset_scenario
H=$(new_home t5-gentle-shell)
run_install "$H" >/dev/null
ENGINE_DIR="$H/.local/share/gs-transcriptor/engine"
mkdir -p "$ENGINE_DIR/node_modules/.bin"
printf '#!/bin/sh\nexit 0\n' >"$ENGINE_DIR/node_modules/.bin/pi"
chmod +x "$ENGINE_DIR/node_modules/.bin/pi"
GENTLE_BIN="$TMP_ROOT/gentle-t5-bin"
mkdir -p "$GENTLE_BIN"
cat >"$GENTLE_BIN/gentle-shell" <<'EOF'
#!/bin/sh
exit 0
EOF
chmod +x "$GENTLE_BIN/gentle-shell"
if ! out=$(STUB_PATH_BASE="$GENTLE_BIN:/usr/bin:/bin" run_gs "$H" --reconfigure --mode daemon --gpu off --port 4522 --whisper-model base </dev/null 2>"$TMP_ROOT/err"); then
	fail "gentle-shell reconfigure failed: $out $(cat "$TMP_ROOT/err")"
fi
assert_file_contains "$H/.config/gs-transcriptor/install.env" "ENGINE='gentle-shell --'" "gentle-shell wins over local pi"
install_electron_stub "$H"
if ! out=$(STUB_PATH_BASE="$GENTLE_BIN:/usr/bin:/bin" run_gs "$H" </dev/null 2>"$TMP_ROOT/err"); then
	fail "gentle-shell launch failed: $out $(cat "$TMP_ROOT/err")"
fi
ENVFILE="$H/.config/gs-transcriptor/daemon.env"
expected_env=$(cat <<EOC
GS_DOT_HOST=127.0.0.1
GS_DOT_PORT=4522
WHISPER_MODEL=base
WHISPER_DEVICE=cpu
TRANSLATOR_CMD='gentle-shell --'
GS_DOT_CONFIG_DIR=$H/.config/gs-dot
EOC
)
assert_eq "$(cat "$ENVFILE")" "$expected_env" "daemon.env with gentle-shell unchanged"
[ ! -e "$ENGINE_DIR/home" ] || fail "gentle-shell mode created a private engine home"
ELOG="$H/electron.log"
assert_no_line_prefix "$ELOG" "GS_DOT_ENGINE_HOME=" "gentle-shell must use the user's own engine home"
assert_no_line_prefix "$ELOG" "GS_DOT_PI_SDK=" "gentle-shell must not set GS_DOT_PI_SDK"
pass "gentle-shell keeps the host engine home and today's daemon env"

# --- bundled gentle-shell outside PATH (menu launches skip the shell profile) --
reset_scenario
H=$(new_home bundled-gentle-shell)
mkdir -p "$H/.gentle-shell/bin"
printf '#!/bin/sh\nexit 0\n' >"$H/.gentle-shell/bin/gentle-shell"
chmod +x "$H/.gentle-shell/bin/gentle-shell"
run_install "$H" >/dev/null
if ! out=$(STUB_PATH_BASE="/usr/bin:/bin" run_gs "$H" --reconfigure --mode daemon --gpu off --port 4523 --whisper-model base </dev/null 2>"$TMP_ROOT/err"); then
	fail "bundled gentle-shell reconfigure failed: $out $(cat "$TMP_ROOT/err")"
fi
assert_file_contains "$H/.config/gs-transcriptor/install.env" "ENGINE='gentle-shell --'" "bundled gentle-shell is detected outside PATH"
install_electron_stub "$H"
# The app must inherit a PATH where the daemon can find the engine.
printf '#!/bin/sh\ncommand -v gentle-shell >"$HOME/engine-path.log"\nexit 0\n' >"$H/.local/share/gs-transcriptor/app/desktop/node_modules/.bin/electron"
if ! out=$(STUB_PATH_BASE="/usr/bin:/bin" run_gs "$H" </dev/null 2>"$TMP_ROOT/err"); then
	fail "bundled gentle-shell launch failed: $out $(cat "$TMP_ROOT/err")"
fi
assert_eq "$(cat "$H/engine-path.log")" "$H/.gentle-shell/bin/gentle-shell" "the app finds the bundled gentle-shell"
pass "a bundled gentle-shell outside PATH is detected and reaches the app"

# A non-executable bundled gentle-shell is ignored.
reset_scenario
H=$(new_home bundled-nonexec)
mkdir -p "$H/.gentle-shell/bin"
printf '#!/bin/sh\nexit 0\n' >"$H/.gentle-shell/bin/gentle-shell"
chmod 644 "$H/.gentle-shell/bin/gentle-shell"
run_install "$H" >/dev/null
STUB_PATH_BASE="/usr/bin:/bin" run_gs "$H" --reconfigure --mode daemon --gpu off --port 4524 --whisper-model base </dev/null >/dev/null 2>"$TMP_ROOT/err" ||
	fail "non-executable bundled reconfigure failed: $(cat "$TMP_ROOT/err")"
assert_file_contains "$H/.config/gs-transcriptor/install.env" "ENGINE=none" "a non-executable bundled gentle-shell is ignored"
pass "a non-executable bundled gentle-shell is ignored"

# A gentle-shell on PATH wins over the bundled one.
reset_scenario
H=$(new_home bundled-and-path)
mkdir -p "$H/.gentle-shell/bin"
printf '#!/bin/sh\nexit 0\n' >"$H/.gentle-shell/bin/gentle-shell"
chmod +x "$H/.gentle-shell/bin/gentle-shell"
run_install "$H" >/dev/null
install_electron_stub "$H"
printf '#!/bin/sh\ncommand -v gentle-shell >"$HOME/engine-path.log"\nexit 0\n' >"$H/.local/share/gs-transcriptor/app/desktop/node_modules/.bin/electron"
STUB_PATH_BASE="$GENTLE_BIN:/usr/bin:/bin" run_gs "$H" --reconfigure --mode daemon --gpu off --port 4525 --whisper-model base </dev/null >/dev/null 2>&1 || fail "bundled-and-path reconfigure failed"
STUB_PATH_BASE="$GENTLE_BIN:/usr/bin:/bin" run_gs "$H" </dev/null >/dev/null 2>&1 || fail "bundled-and-path launch failed"
assert_eq "$(cat "$H/engine-path.log")" "$GENTLE_BIN/gentle-shell" "gentle-shell on PATH wins over the bundled one"
pass "gentle-shell on PATH wins over the bundled one"

printf 'all tests passed\n'
