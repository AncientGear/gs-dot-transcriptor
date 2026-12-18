#!/bin/sh
# Daemon mode tests for gs-transcriptor (T2). POSIX sh, no external runner.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
unset XDG_CONFIG_HOME GS_TRANSCRIPTOR_HOME GS_TRANSCRIPTOR_BIN_DIR GS_TRANSCRIPTOR_REPO GS_TRANSCRIPTOR_REF || true
TMP_ROOT=$(mktemp -d -t gs-transcriptor-daemon-tests.XXXXXX)
STUB_BIN="$TMP_ROOT/stub-bin"

cleanup() {
	if [ -d "$TMP_ROOT" ]; then
		for pidf in $(find "$TMP_ROOT" -name daemon.pid -type f 2>/dev/null); do
			pid=$(cat "$pidf" 2>/dev/null || true)
			[ -n "$pid" ] && kill "$pid" 2>/dev/null || true
		done
	fi
	rm -rf "$TMP_ROOT"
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
	TEST_SYSTEMCTL_STOP=ok
	TEST_SYSTEMCTL_DISABLE=ok
	TEST_NVIDIA=ok
	TEST_CURL=ok
	TEST_PYTHON_OLD=0
	TEST_LAUNCHCTL=loaded
	TEST_HEALTH_TIMEOUT=120
}

run_gs() {
	home=$1
	shift
	HOME="$home" \
	PATH="$STUB_BIN:$PATH" \
	STUB_LOG="$home/stub.log" \
	STUB_OS="${TEST_OS:-Linux}" \
	STUB_SYSTEMCTL="${TEST_SYSTEMCTL:-ok}" \
	STUB_SYSTEMCTL_STOP="${TEST_SYSTEMCTL_STOP:-ok}" \
	STUB_SYSTEMCTL_DISABLE="${TEST_SYSTEMCTL_DISABLE:-ok}" \
	STUB_NVIDIA="${TEST_NVIDIA:-ok}" \
	STUB_CURL="${TEST_CURL:-ok}" \
	STUB_PYTHON_OLD="${TEST_PYTHON_OLD:-0}" \
	STUB_LAUNCHCTL="${TEST_LAUNCHCTL:-loaded}" \
	GS_TRANSCRIPTOR_HEALTH_TIMEOUT="${TEST_HEALTH_TIMEOUT:-120}" \
	"$home/.local/bin/gs-transcriptor" "$@"
}

setup_daemon() {
	home=$1
	shift
	run_gs "$home" setup --mode daemon "$@" </dev/null >/dev/null 2>&1 || fail "setup failed for $home"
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
  *" stop "*) [ "${STUB_SYSTEMCTL_STOP:-ok}" = ok ] || exit 1 ;;
  *" disable "*) [ "${STUB_SYSTEMCTL_DISABLE:-ok}" = ok ] || exit 1 ;;
  *" is-active "*) printf 'active\n'; exit 0 ;;
  *" is-enabled "*) printf 'enabled\n'; exit 0 ;;
esac
exit 0
EOF
	chmod +x "$STUB_BIN/systemctl"

	cat >"$STUB_BIN/launchctl" <<'EOF'
#!/bin/sh
printf 'launchctl %s\n' "$*" >>"${STUB_LOG:-/dev/null}"
if [ "${1:-}" = print ]; then
  [ "${STUB_LAUNCHCTL:-loaded}" = loaded ] || exit 1
fi
exit 0
EOF
	chmod +x "$STUB_BIN/launchctl"

	cat >"$STUB_BIN/curl" <<'EOF'
#!/bin/sh
printf 'curl %s\n' "$*" >>"${STUB_LOG:-/dev/null}"
[ "${STUB_CURL:-ok}" = ok ] || exit 7
exit 0
EOF
	chmod +x "$STUB_BIN/curl"

	cat >"$STUB_BIN/journalctl" <<'EOF'
#!/bin/sh
printf 'journalctl %s\n' "$*" >>"${STUB_LOG:-/dev/null}"
exit 0
EOF
	chmod +x "$STUB_BIN/journalctl"

	cat >"$STUB_BIN/tail" <<'EOF'
#!/bin/sh
printf 'tail %s\n' "$*" >>"${STUB_LOG:-/dev/null}"
exit 0
EOF
	chmod +x "$STUB_BIN/tail"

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
if [ "${1:-}" = "-m" ] && [ "${2:-}" = "app.main" ]; then
  sleep 300 &
  child=$!
  trap 'kill "$child" 2>/dev/null; exit 0' TERM
  wait "$child"
fi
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

# --- Linux systemd user service: env, unit, venv, key handling, status/logs/stop
H=$(new_home linux-systemd)
run_install "$H" >/dev/null
setup_daemon "$H" --gpu off --port 4321 --source-lang en --target-lang es --engine pi --whisper-model base
SECRET="super-secret-token-linux-123"
mkdir -p "$H/.config/gs-dot"
printf '%s\n' "$SECRET" >"$H/.config/gs-dot/token"
chmod 600 "$H/.config/gs-dot/token"

if ! out=$(run_gs "$H" start 2>"$TMP_ROOT/err"); then
	fail "linux start exited non-zero: $out $(cat "$TMP_ROOT/err")"
fi
ENVFILE="$H/.config/gs-transcriptor/daemon.env"
UNIT="$H/.config/systemd/user/gs-transcriptor.service"
[ -f "$ENVFILE" ] || fail "start did not write daemon.env"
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
assert_file_contains "$ENVFILE" "GS_DOT_CONFIG_DIR=$H/.config/gs-dot" "daemon.env GS_DOT_CONFIG_DIR"
case "$(cat "$ENVFILE")" in *"=$H/.config/gs-transcriptor"*) fail "daemon.env points GS_DOT_CONFIG_DIR at gs-transcriptor" ;; esac
pass "daemon.env GS_DOT_CONFIG_DIR is the gs-dot daemon data dir"

assert_file_contains "$UNIT" "[Unit]" "systemd unit"
assert_file_contains "$UNIT" "WorkingDirectory=$H/.local/share/gs-transcriptor/app/backend" "systemd unit"
assert_file_contains "$UNIT" "EnvironmentFile=$ENVFILE" "systemd unit"
assert_file_contains "$UNIT" "ExecStart=\"$H/.local/share/gs-transcriptor/venv/bin/python\" -m app.main" "systemd unit"
assert_file_contains "$UNIT" "Restart=on-failure" "systemd unit"
assert_file_contains "$UNIT" "WantedBy=default.target" "systemd unit"
[ -x "$H/.local/share/gs-transcriptor/venv/bin/python" ] || fail "start did not create the venv"
[ -f "$H/.local/share/gs-transcriptor/venv/.gs-transcriptor-deps" ] || fail "start did not store the requirements hash"
assert_file_contains "$H/stub.log" "systemctl --user daemon-reload" "systemd start"
assert_file_contains "$H/stub.log" "systemctl --user enable gs-transcriptor.service" "systemd start"
assert_file_contains "$H/stub.log" "systemctl --user restart gs-transcriptor.service" "systemd start"
assert_eq "$(count_matches 'pip install -q -r .*backend/requirements.txt$' "$H/stub.log")" "1" "CPU requirements installed"
assert_eq "$(count_matches 'requirements-gpu.txt' "$H/stub.log")" "0" "GPU requirements not installed when GPU=off"
pass "systemd unit, venv and CPU requirements"

assert_contains "$out" "$H/.config/gs-dot/token" "non-TTY start output shows the key path"
assert_not_contains "$out" "$SECRET" "non-TTY start output"
assert_not_contains "$(cat "$TMP_ROOT/err")" "$SECRET" "non-TTY start stderr"
assert_key_absent "$ENVFILE" "$SECRET" "daemon.env"
assert_key_absent "$UNIT" "$SECRET" "unit"
assert_key_absent "$H/stub.log" "$SECRET" "stub log"
pass "access key never appears in written files or non-TTY output"

# Idempotent start: same venv work, same single unit.
pip_before=$(count_matches 'pip install -q -r .*backend/requirements.txt$' "$H/stub.log")
if ! run_gs "$H" start >/dev/null 2>&1; then
	fail "second linux start exited non-zero"
fi
assert_eq "$(count_matches 'pip install -q -r .*backend/requirements.txt$' "$H/stub.log")" "$pip_before" "second start must not reinstall unchanged requirements"
assert_eq "$(count_matches 'systemctl --user restart gs-transcriptor.service$' "$H/stub.log")" "2" "second start restarts the running systemd unit"
pass "systemd start restarts the running unit without reinstalling"

# Changed requirements trigger a venv update.
stamp_before=$(cat "$H/.local/share/gs-transcriptor/venv/.gs-transcriptor-deps")
printf '\n# changed requirement marker\n' >>"$H/.local/share/gs-transcriptor/app/backend/requirements.txt"
if ! run_gs "$H" start >/dev/null 2>&1; then
	fail "start after requirements change exited non-zero"
fi
assert_eq "$(count_matches 'pip install -q -r .*backend/requirements.txt$' "$H/stub.log")" "$((pip_before + 1))" "changed requirements install again"
stamp_after=$(cat "$H/.local/share/gs-transcriptor/venv/.gs-transcriptor-deps")
[ "$stamp_before" != "$stamp_after" ] || fail "requirements hash was not updated"
pass "requirements hash updates the venv when the app requirements change"

out=$(run_gs "$H" status)
assert_contains "$out" "modo: daemon" "status"
assert_contains "$out" "puerto: 4321" "status"
assert_contains "$out" "gpu: off (CPU)" "status"
assert_contains "$out" "servicio: active (systemd usuario)" "status"
assert_contains "$out" "health: ok (http://127.0.0.1:4321/health)" "status"
pass "status shows service state, health, mode, port and GPU"

out=$(run_gs "$H" logs)
assert_file_contains "$H/stub.log" "journalctl --user -u gs-transcriptor.service -f" "logs follows journalctl"
pass "logs follows journalctl on Linux systemd"

out=$(run_gs "$H" stop)
assert_contains "$out" "detenido" "stop output"
assert_file_contains "$H/stub.log" "systemctl --user stop gs-transcriptor.service" "stop"
[ -f "$UNIT" ] || fail "stop removed the systemd unit"
[ -f "$ENVFILE" ] || fail "stop removed daemon.env"
[ -x "$H/.local/share/gs-transcriptor/venv/bin/python" ] || fail "stop removed the venv"
[ -f "$H/.config/gs-dot/token" ] || fail "stop removed the token"
pass "stop stops the service and removes nothing"

# daemon_remove hook removes the unit and disables the service (bin/gs-transcriptor must call it).
HOME="$H" PATH="$STUB_BIN:$PATH" STUB_LOG="$H/stub.log" STUB_OS=Linux STUB_SYSTEMCTL=ok \
	sh -c '. "$1/lib/gs-transcriptor/common.sh"; . "$1/lib/gs-transcriptor/daemon.sh"; daemon_remove' sh "$H/.local/share/gs-transcriptor/app" >/dev/null 2>&1 || fail "daemon_remove failed"
assert_file_absent "$UNIT" "daemon_remove"
assert_file_contains "$H/stub.log" "systemctl --user disable --now gs-transcriptor.service" "daemon_remove disables"
[ -f "$ENVFILE" ] || fail "daemon_remove removed daemon.env"
pass "daemon_remove removes the unit and disables the service"

# --- GPU on + ENGINE=none + systemctl unavailable fallback (nohup), idempotent
reset_scenario
TEST_SYSTEMCTL=fail
TEST_NVIDIA=ok
H=$(new_home gpu-nohup)
run_install "$H" >/dev/null
setup_daemon "$H" --gpu on --port 4472 --engine none --whisper-model small
SECRET="super-secret-token-nohup-456"
mkdir -p "$H/.config/gs-dot"
printf '%s\n' "$SECRET" >"$H/.config/gs-dot/token"
chmod 600 "$H/.config/gs-dot/token"

if ! out=$(run_gs "$H" start 2>"$TMP_ROOT/err"); then
	fail "nohup start exited non-zero: $out $(cat "$TMP_ROOT/err")"
fi
ENVFILE="$H/.config/gs-transcriptor/daemon.env"
assert_file_absent "$H/.config/systemd/user/gs-transcriptor.service" "nohup fallback must not write a systemd unit"
expected_env=$(cat <<EOC
GS_DOT_HOST=127.0.0.1
GS_DOT_PORT=4472
WHISPER_MODEL=small
WHISPER_DEVICE=cuda
TRANSLATOR=none
GS_DOT_CONFIG_DIR=$H/.config/gs-dot
EOC
)
assert_eq "$(cat "$ENVFILE")" "$expected_env" "daemon.env content with GPU=on and ENGINE=none"
assert_eq "$(count_matches 'pip install -q -r .*backend/requirements-gpu.txt$' "$H/stub.log")" "1" "GPU requirements installed when GPU=on"
PIDFILE="$H/.local/share/gs-transcriptor/run/daemon.pid"
[ -f "$PIDFILE" ] || fail "nohup start did not write the pid file"
pid1=$(cat "$PIDFILE")
case "$pid1" in
	''|*[!0-9]*) fail "pid file does not contain a numeric pid: $pid1" ;;
esac
kill -0 "$pid1" 2>/dev/null || fail "nohup daemon pid $pid1 is not alive"
LOGFILE="$H/.local/share/gs-transcriptor/logs/daemon.log"
[ -f "$LOGFILE" ] || fail "nohup start did not create the log file"
assert_contains "$out" "$H/.config/gs-dot/token" "nohup non-TTY output shows the key path"
assert_not_contains "$out" "$SECRET" "nohup non-TTY output"
assert_key_absent "$ENVFILE" "$SECRET" "daemon.env"
assert_key_absent "$PIDFILE" "$SECRET" "pid file"
assert_key_absent "$LOGFILE" "$SECRET" "daemon log"
assert_key_absent "$H/stub.log" "$SECRET" "stub log"
pass "GPU=on installs GPU requirements, sets cuda, falls back to nohup, and never leaks the key"

# second start restarts the running daemon
if ! run_gs "$H" start >/dev/null 2>&1; then
	fail "second nohup start exited non-zero"
fi
pid2=$(cat "$PIDFILE")
[ "$pid2" != "$pid1" ] || fail "second start did not restart the nohup pid"
if kill -0 "$pid1" 2>/dev/null; then fail "second start left the old nohup pid running"; fi
assert_eq "$(count_matches 'venv-python -m app.main$' "$H/stub.log")" "2" "second start restarts exactly one daemon"
pass "nohup start stops and restarts the running daemon"

out=$(run_gs "$H" status)
assert_contains "$out" "modo: daemon" "status"
assert_contains "$out" "puerto: 4472" "status"
assert_contains "$out" "gpu: on (CUDA)" "status"
assert_contains "$out" "servicio: activo (pid $pid2)" "status"
assert_contains "$out" "health: ok" "status"
pass "status shows the nohup daemon state"

out=$(run_gs "$H" logs)
assert_file_contains "$H/stub.log" "tail -n 100 -f $LOGFILE" "logs tails the log file"
pass "logs tails the log file without systemd"

out=$(run_gs "$H" stop)
assert_contains "$out" "detenido" "nohup stop output"
if kill -0 "$pid2" 2>/dev/null; then
	fail "nohup stop left pid $pid2 running"
fi
[ ! -f "$PIDFILE" ] || fail "nohup stop left the pid file"
[ -f "$ENVFILE" ] || fail "nohup stop removed daemon.env"
[ -x "$H/.local/share/gs-transcriptor/venv/bin/python" ] || fail "nohup stop removed the venv"
pass "nohup stop kills the daemon and removes nothing else"

# stale pid file pointing at an unrelated process is dropped, never signaled
sleep 20 &
stray=$!
printf '%s\n' "$stray" >"$PIDFILE"
run_gs "$H" stop >/dev/null 2>&1
kill -0 "$stray" 2>/dev/null || fail "stop signaled an unrelated pid from a stale pid file"
[ ! -f "$PIDFILE" ] || fail "stop kept the stale pid file"
printf '%s\n' "$stray" >"$PIDFILE"
run_gs "$H" start >/dev/null 2>&1 || fail "start with a stale pid file failed"
kill -0 "$stray" 2>/dev/null || fail "start signaled an unrelated pid from a stale pid file"
[ "$(cat "$PIDFILE")" != "$stray" ] || fail "start trusted the stale pid"
run_gs "$H" stop >/dev/null 2>&1
kill "$stray" 2>/dev/null || true
pass "stale pid file never targets an unrelated process"

# --- Linux GPU auto: working nvidia-smi selects CUDA, failing one selects CPU
reset_scenario
TEST_NVIDIA=ok
H=$(new_home gpu-auto)
run_install "$H" >/dev/null
setup_daemon "$H" --gpu auto --port 4475 --engine pi --whisper-model base
run_gs "$H" start >/dev/null 2>&1 || fail "gpu auto start exited non-zero"
assert_file_contains "$H/.config/gs-transcriptor/daemon.env" "WHISPER_DEVICE=cuda" "auto GPU with working nvidia-smi"
assert_eq "$(count_matches 'pip install -q -r .*backend/requirements-gpu.txt$' "$H/stub.log")" "1" "auto GPU requirements installed"
run_gs "$H" stop >/dev/null 2>&1
pass "GPU=auto on Linux installs GPU requirements when nvidia-smi works"

reset_scenario
TEST_NVIDIA=fail
H=$(new_home gpu-auto-fail)
run_install "$H" >/dev/null
setup_daemon "$H" --gpu auto --port 4476 --engine pi --whisper-model base
run_gs "$H" start >/dev/null 2>&1 || fail "gpu auto fail start exited non-zero"
assert_file_contains "$H/.config/gs-transcriptor/daemon.env" "WHISPER_DEVICE=cpu" "auto GPU without nvidia-smi"
assert_eq "$(count_matches 'requirements-gpu.txt' "$H/stub.log")" "0" "no GPU requirements when nvidia-smi fails"
run_gs "$H" stop >/dev/null 2>&1
pass "GPU=auto on Linux stays CPU when nvidia-smi fails"

# --- macOS: launchd plist, always CPU and never GPU wheels
reset_scenario
TEST_OS=Darwin
TEST_NVIDIA=ok
H=$(new_home macos)
run_install "$H" >/dev/null
setup_daemon "$H" --gpu on --port 4473 --engine pi --whisper-model base
SECRET="super-secret-token-macos-789"
mkdir -p "$H/.config/gs-dot"
printf '%s\n' "$SECRET" >"$H/.config/gs-dot/token"
chmod 600 "$H/.config/gs-dot/token"
if ! out=$(run_gs "$H" start 2>"$TMP_ROOT/err"); then
	fail "macOS start exited non-zero: $out $(cat "$TMP_ROOT/err")"
fi
PLIST="$H/Library/LaunchAgents/com.ancientgear.gs-transcriptor.plist"
[ -f "$PLIST" ] || fail "macOS start did not write the launchd plist"
assert_file_contains "$PLIST" "<string>com.ancientgear.gs-transcriptor</string>" "plist label"
assert_file_contains "$PLIST" "<string>$H/.local/share/gs-transcriptor/venv/bin/python</string>" "plist program"
assert_file_contains "$PLIST" "<string>-m</string>" "plist args"
assert_file_contains "$PLIST" "<string>app.main</string>" "plist args"
assert_file_contains "$PLIST" "<string>$H/.local/share/gs-transcriptor/app/backend</string>" "plist working directory"
assert_file_contains "$PLIST" "<key>WHISPER_DEVICE</key>" "plist env"
assert_file_contains "$PLIST" "<string>$H/.local/share/gs-transcriptor/logs/daemon.log</string>" "plist log path"
assert_file_contains "$PLIST" "<key>RunAtLoad</key>" "plist RunAtLoad"
assert_file_contains "$H/.config/gs-transcriptor/daemon.env" "WHISPER_DEVICE=cpu" "macOS daemon.env is CPU even with --gpu on"
assert_file_absent "$H/.config/systemd/user/gs-transcriptor.service" "macOS must not write a systemd unit"
assert_eq "$(count_matches 'requirements-gpu.txt' "$H/stub.log")" "0" "macOS must never install GPU wheels"
assert_file_contains "$H/stub.log" "launchctl bootout gui/$(id -u)/com.ancientgear.gs-transcriptor" "launchctl bootout"
assert_file_contains "$H/stub.log" "launchctl bootstrap gui/$(id -u) $PLIST" "launchctl bootstrap"
assert_contains "$out" "$H/.config/gs-dot/token" "macOS non-TTY output shows the key path"
assert_not_contains "$out" "$SECRET" "macOS non-TTY output"
assert_key_absent "$PLIST" "$SECRET" "plist"
assert_key_absent "$H/.config/gs-transcriptor/daemon.env" "$SECRET" "daemon.env"
assert_key_absent "$H/stub.log" "$SECRET" "stub log"
pass "macOS uses a launchd plist, stays on CPU and never installs GPU wheels"

out=$(run_gs "$H" status)
assert_contains "$out" "modo: daemon" "macOS status"
assert_contains "$out" "puerto: 4473" "macOS status"
assert_contains "$out" "gpu: off (CPU)" "macOS status"
assert_contains "$out" "servicio: activo (launchd)" "macOS status"
assert_contains "$out" "health: ok" "macOS status"
pass "macOS status shows launchd state, health, mode, port and GPU"

out=$(run_gs "$H" stop)
assert_contains "$out" "detenido" "macOS stop output"
assert_file_contains "$H/stub.log" "launchctl bootout gui/$(id -u)/com.ancientgear.gs-transcriptor" "launchctl stop"
[ -f "$PLIST" ] || fail "macOS stop removed the plist"
[ -f "$H/.config/gs-transcriptor/daemon.env" ] || fail "macOS stop removed daemon.env"
pass "macOS stop boots out the agent and removes nothing"

# --- Python version requirement
reset_scenario
TEST_PYTHON_OLD=1
H=$(new_home python)
run_install "$H" >/dev/null
setup_daemon "$H" --gpu off --port 4477 --engine pi --whisper-model base
set +e
out=$(run_gs "$H" start 2>&1)
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "old python3 should exit non-zero"
assert_contains "$out" "Python 3.10" "old python3 Spanish error"
[ ! -d "$H/.local/share/gs-transcriptor/venv" ] || fail "old python3 should not create a venv"
pass "old python3 fails with a clear Spanish error"

reset_scenario
MINBIN="$TMP_ROOT/minbin"
mkdir -p "$MINBIN"
ln -s "$(command -v dirname)" "$MINBIN/dirname"
ln -s "$(command -v readlink)" "$MINBIN/readlink"
set +e
out=$(HOME="$H" PATH="$MINBIN" "$H/.local/bin/gs-transcriptor" start 2>&1)
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "missing python3 should exit non-zero"
assert_contains "$out" "falta python3" "missing python3 Spanish error"
[ ! -d "$H/.local/share/gs-transcriptor/venv" ] || fail "missing python3 should not create a venv"
pass "missing python3 fails with a clear Spanish error"

# --- preserve: uninstall --purge still works in daemon mode with no service running
reset_scenario
H=$(new_home uninstall-daemon)
run_install "$H" >/dev/null
setup_daemon "$H" --gpu off --port 4478 --engine pi --whisper-model base
mkdir -p "$H/.config/gs-dot"
printf 'uninstall-secret\n' >"$H/.config/gs-dot/token"
if ! out=$(run_gs "$H" uninstall --purge 2>&1); then
	fail "uninstall --purge exited non-zero in daemon mode: $out"
fi
[ ! -e "$H/.local/share/gs-transcriptor" ] || fail "uninstall --purge left the app/home dir"
[ ! -e "$H/.config/gs-transcriptor" ] || fail "uninstall --purge left the config dir"
[ ! -e "$H/.config/gs-dot" ] || fail "uninstall --purge left the daemon data dir"
assert_contains "$out" "clave de acceso" "uninstall --purge mentions the access key"
assert_contains "$out" "desinstalado" "uninstall output"
pass "uninstall --purge still works in daemon mode without a running service"

# uninstall --purge after a started daemon removes venv/logs/run too (T2 verification blocker 1)
reset_scenario; TEST_SYSTEMCTL=fail
H=$(new_home uninstall-started)
run_install "$H" >/dev/null
setup_daemon "$H" --gpu off --port 4479 --engine pi --whisper-model base
mkdir -p "$H/.config/gs-dot"
printf 'started-secret\n' >"$H/.config/gs-dot/token"
run_gs "$H" start >/dev/null 2>&1 || fail "start before uninstall"
out=$(run_gs "$H" uninstall --purge 2>&1) || fail "uninstall --purge after start: $out"
[ ! -e "$H/.local/share/gs-transcriptor" ] || fail "uninstall --purge left daemon artifacts: $(find "$H/.local/share/gs-transcriptor" -maxdepth 2)"
[ ! -e "$H/.config/gs-transcriptor" ] || fail "uninstall --purge left config"
[ ! -e "$H/.config/gs-dot" ] || fail "uninstall --purge left the daemon data dir"
pass "uninstall --purge removes venv, logs and run after a started daemon"

# R3-005/R4-003: uninstall fails and keeps app/service/runtime when stop/disable fails
reset_scenario
H=$(new_home remove-fail)
run_install "$H" >/dev/null
setup_daemon "$H" --gpu off --port 4481 --engine pi --whisper-model base
mkdir -p "$H/.config/gs-dot"
printf 'fail-secret\n' >"$H/.config/gs-dot/token"
run_gs "$H" start >/dev/null 2>&1 || fail "start before remove failure"
UNIT="$H/.config/systemd/user/gs-transcriptor.service"
VENV="$H/.local/share/gs-transcriptor/venv"
for mode in stop disable manager; do
	reset_scenario
	case "$mode" in
		stop) TEST_SYSTEMCTL_STOP=fail ;;
		disable) TEST_SYSTEMCTL_DISABLE=fail ;;
		manager) TEST_SYSTEMCTL=fail ;;
	esac
	set +e; out=$(run_gs "$H" uninstall --purge 2>&1); rc=$?; set -e
	[ "$rc" -ne 0 ] || fail "uninstall with $mode failure must exit non-zero: $out"
	assert_contains "$out" "no pude" "uninstall $mode failure message"
	[ -f "$UNIT" ] && [ -d "$VENV" ] && [ -d "$H/.local/share/gs-transcriptor/app" ] && [ -d "$H/.config/gs-transcriptor" ] && [ -d "$H/.config/gs-dot" ] || fail "uninstall with $mode failure deleted service, runtime, app or config"
done
reset_scenario
run_gs "$H" uninstall --purge >/dev/null 2>&1 || fail "retry uninstall after failures"
[ ! -e "$H/.local/share/gs-transcriptor" ] && [ ! -e "$H/.config/gs-transcriptor" ] && [ ! -e "$H/.config/gs-dot" ] || fail "retry uninstall left files"
pass "uninstall keeps service/runtime/app and fails when stop/disable fails, then retry succeeds"

# the systemd unit survives a HOME with spaces (T2 verification blocker 2)
reset_scenario
H="$TMP_ROOT/home with spaces"; mkdir -p "$H"
run_install "$H" >/dev/null
setup_daemon "$H" --gpu off --port 4480 --engine pi --whisper-model base
run_gs "$H" start >/dev/null 2>&1 || fail "start with space in HOME"
UNIT="$H/.config/systemd/user/gs-transcriptor.service"
esc_h=$(printf '%s' "$H" | sed 's/ /\\x20/g')
assert_file_contains "$UNIT" "WorkingDirectory=$esc_h/.local/share/gs-transcriptor/app/backend" "escaped WorkingDirectory"
assert_file_contains "$UNIT" "EnvironmentFile=$esc_h/.config/gs-transcriptor/daemon.env" "escaped EnvironmentFile"
assert_file_contains "$UNIT" "ExecStart=\"$H/.local/share/gs-transcriptor/venv/bin/python\" -m app.main" "quoted ExecStart"
if command -v systemd-analyze >/dev/null 2>&1; then
	verify_out=$(systemd-analyze --user verify "$UNIT" 2>&1 || true)
	case "$verify_out" in
		*"is not executable"*|*"not absolute"*|*"unknown escape"*) fail "systemd splits a path: $verify_out" ;;
	esac
fi
run_gs "$H" stop >/dev/null 2>&1 || true
pass "systemd unit escapes paths with spaces"

printf 'all tests passed\n'
