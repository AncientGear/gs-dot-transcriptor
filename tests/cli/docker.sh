#!/bin/sh
# Docker mode tests for gs-transcriptor (T3, S2). POSIX sh, no external runner.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
unset XDG_CONFIG_HOME XDG_DATA_HOME GS_TRANSCRIPTOR_HOME GS_TRANSCRIPTOR_BIN_DIR GS_TRANSCRIPTOR_REPO GS_TRANSCRIPTOR_REF GS_TRANSCRIPTOR_IMAGE GS_TRANSCRIPTOR_SKIP_NPM || true
GS_TRANSCRIPTOR_SKIP_NPM=1
export GS_TRANSCRIPTOR_SKIP_NPM
TMP_ROOT=$(mktemp -d -t gs-transcriptor-docker-tests.XXXXXX)
STUB_BIN="$TMP_ROOT/stub-bin"
CLI_PID=""
trap 'if [ -n "${CLI_PID:-}" ]; then kill "$CLI_PID" 2>/dev/null || true; fi; rm -rf "$TMP_ROOT"' 0 1 2 15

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
assert_file_not_contains() {
	[ -f "$1" ] || fail "$3: missing file $1"
	if grep -F -- "$2" "$1" >/dev/null 2>&1; then
		fail "$3: $1 unexpectedly contains [$2]"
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
line_of() {
	grep -n -E -- "$1" "$2" 2>/dev/null | head -1 | cut -d: -f1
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
	TEST_DOCKER_DAEMON=ok
	TEST_COMPOSE=ok
	TEST_COMPOSE_DOWN=ok
	TEST_CURL=ok
	TEST_NVIDIA=fail
	TEST_UID=1000
	TEST_GID=1000
	TEST_RUNNING=running
	TEST_HEALTH_TIMEOUT=5
	TEST_IMAGE=""
	TEST_ELECTRON_EXIT=0
	TEST_ELECTRON_SLEEP=""
	TEST_UP_SLEEP=""
}

stub_env() {
	home=$1
	printf '%s\n' \
		"HOME=$home" \
		"PATH=$STUB_BIN:$PATH" \
		"STUB_LOG=$home/stub.log" \
		"STUB_ELECTRON_LOG=$home/electron.log" \
		"STUB_ELECTRON_EXIT=${TEST_ELECTRON_EXIT:-0}" \
		"STUB_ELECTRON_SLEEP=${TEST_ELECTRON_SLEEP:-}" \
		"STUB_UP_SLEEP=${TEST_UP_SLEEP:-}" \
		"STUB_OS=${TEST_OS:-Linux}" \
		"STUB_DOCKER_DAEMON=${TEST_DOCKER_DAEMON:-ok}" \
		"STUB_COMPOSE=${TEST_COMPOSE:-ok}" \
		"STUB_COMPOSE_DOWN=${TEST_COMPOSE_DOWN:-ok}" \
		"STUB_CURL=${TEST_CURL:-ok}" \
		"STUB_NVIDIA=${TEST_NVIDIA:-fail}" \
		"STUB_UID=${TEST_UID:-1000}" \
		"STUB_GID=${TEST_GID:-1000}" \
		"STUB_RUNNING=${TEST_RUNNING:-running}" \
		"GS_TRANSCRIPTOR_HEALTH_TIMEOUT=${TEST_HEALTH_TIMEOUT:-5}" \
		"GS_TRANSCRIPTOR_IMAGE=${TEST_IMAGE:-}"
}

run_gs() {
	home=$1
	shift
	(
		eval "$(stub_env "$home")"
		export HOME PATH STUB_LOG STUB_ELECTRON_LOG STUB_ELECTRON_EXIT STUB_ELECTRON_SLEEP STUB_UP_SLEEP \
			STUB_OS STUB_DOCKER_DAEMON STUB_COMPOSE STUB_COMPOSE_DOWN STUB_CURL STUB_NVIDIA \
			STUB_UID STUB_GID STUB_RUNNING GS_TRANSCRIPTOR_HEALTH_TIMEOUT GS_TRANSCRIPTOR_IMAGE
		exec "$home/.local/bin/gs-transcriptor" "$@"
	)
}

install_electron_stub() {
	home=$1
	edir="$home/.local/share/gs-transcriptor/app/desktop/node_modules/.bin"
	mkdir -p "$edir"
	cat >"$edir/electron" <<'EOF'
#!/bin/sh
{
	printf 'pid=%s\n' "$$"
	printf 'cwd=%s\n' "$(pwd)"
	printf 'argv=%s\n' "$*"
	env | sort
} >"${STUB_ELECTRON_LOG:?}"
printf 'electron %s\n' "$*" >>"${STUB_LOG:-/dev/null}"
if [ -n "${STUB_ELECTRON_SLEEP:-}" ]; then
	exec sleep "$STUB_ELECTRON_SLEEP"
fi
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
[ "${STUB_NVIDIA:-fail}" = ok ] || exit 1
printf 'GPU 0: Stub\n'
exit 0
EOF
	chmod +x "$STUB_BIN/nvidia-smi"

	cat >"$STUB_BIN/curl" <<'EOF'
#!/bin/sh
printf 'curl %s\n' "$*" >>"${STUB_LOG:-/dev/null}"
[ "${STUB_CURL:-ok}" = ok ] || exit 7
exit 0
EOF
	chmod +x "$STUB_BIN/curl"

	cat >"$STUB_BIN/id" <<'EOF'
#!/bin/sh
case "${1:-}" in
  -u) printf '%s\n' "${STUB_UID:-1000}" ;;
  -g) printf '%s\n' "${STUB_GID:-1000}" ;;
  *)  printf '%s\n' "${STUB_UID:-1000}" ;;
esac
exit 0
EOF
	chmod +x "$STUB_BIN/id"

	cat >"$STUB_BIN/docker" <<'EOF'
#!/bin/sh
printf 'docker %s\n' "$*" >>"${STUB_LOG:-/dev/null}"
state="${STUB_DOCKER_STATE:-${STUB_LOG%/*}/docker.running}"
if [ "${1:-}" = "info" ]; then
  [ "${STUB_DOCKER_DAEMON:-ok}" = ok ] || exit 1
  exit 0
fi
if [ "${1:-}" = "compose" ]; then
  case " $* " in
    *" version "*)
      [ "${STUB_COMPOSE:-ok}" = ok ] || exit 1
      printf 'Docker Compose version v2.0.0-stub\n'
      exit 0
      ;;
    *" ps "*)
      if [ -f "$state" ]; then printf 'gs-transcriptor\n'; fi
      exit 0
      ;;
    *" up "*)
      if [ -n "${STUB_UP_SLEEP:-}" ]; then sleep "$STUB_UP_SLEEP"; fi
      : >"$state"
      exit 0
      ;;
    *" stop "*)
      rm -f "$state"
      exit 0
      ;;
    *" down "*)
      [ "${STUB_COMPOSE_DOWN:-ok}" = ok ] || exit 1
      rm -f "$state"
      ;;
    *" logs "*)
      exit 0
      ;;
  esac
fi
exit 0
EOF
	chmod +x "$STUB_BIN/docker"
}

make_stubs
reset_scenario

# --- Linux CPU: compose shape, launch order/env, stop on exit, key handling --
H=$(new_home linux-cpu)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu off --port 4321 --whisper-model base --engine pi </dev/null >/dev/null 2>&1 || fail "reconfigure failed"
install_electron_stub "$H"
SECRET="super-secret-token-docker-cpu-123"
BIND_DIR="$H/.config/gs-transcriptor/docker"
mkdir -p "$BIND_DIR"
chmod 700 "$BIND_DIR"
printf '%s\n' "$SECRET" >"$BIND_DIR/token"
chmod 600 "$BIND_DIR/token"

if ! out=$(run_gs "$H" </dev/null 2>"$TMP_ROOT/err"); then
	fail "linux cpu launch exited non-zero: $out $(cat "$TMP_ROOT/err")"
fi
COMPOSE="$H/.local/share/gs-transcriptor/docker/compose.yaml"
[ -f "$COMPOSE" ] || fail "launch did not write $COMPOSE"
assert_mode "$BIND_DIR" 700 "docker bind dir"
assert_file_contains "$COMPOSE" "ghcr.io/ancientgear/gs-dot:latest" "compose image"
assert_file_not_contains "$COMPOSE" "ghcr.io/ancientgear/gs-dot:latest-gpu" "compose CPU image is not GPU"
assert_file_contains "$COMPOSE" "127.0.0.1:4321:4318" "compose loopback port"
assert_file_contains "$COMPOSE" "$BIND_DIR" "compose bind source"
assert_file_contains "$COMPOSE" "/home/app/.config/gs-dot" "compose bind target"
assert_file_contains "$COMPOSE" "GS_DOT_ALLOWED_ORIGINS" "compose allowed origins"
assert_file_contains "$COMPOSE" "http://127.0.0.1:4321,http://localhost:4321" "compose allowed origins value"
assert_file_contains "$COMPOSE" "WHISPER_MODEL: 'base'" "compose whisper model"
assert_file_contains "$COMPOSE" "WHISPER_DEVICE: 'cpu'" "compose whisper device"
assert_file_not_contains "$COMPOSE" "gpus" "CPU compose must not request gpus"
assert_file_not_contains "$COMPOSE" "build:" "compose never builds"
assert_file_not_contains "$COMPOSE" "user:" "uid 1000 uses the image default user"
assert_file_not_contains "$COMPOSE" "gs-transcriptor-init" "uid 1000 needs no init service"
assert_file_contains "$COMPOSE" "name: gs-transcriptor" "compose project name"
assert_file_contains "$COMPOSE" "source: gs-transcriptor-home" "compose named volume source"
assert_file_contains "$COMPOSE" "target: /home/app" "compose named volume target"
assert_file_contains "$COMPOSE" "  gs-transcriptor-home:" "compose top-level volume declaration"
pass "CPU compose uses the GHCR image, loopback port, 0700 bind dir and install.env values"

ELOG="$H/electron.log"
[ -f "$ELOG" ] || fail "launch did not run Electron"
assert_line "$ELOG" "cwd=$H/.local/share/gs-transcriptor/app/desktop" "Electron cwd"
assert_line "$ELOG" "argv=." "Electron argv"
assert_line "$ELOG" "GS_DOT_URL=http://127.0.0.1:4321" "Electron GS_DOT_URL"
assert_line "$ELOG" "GS_DOT_TOKEN_FILE=$BIND_DIR/token" "Electron GS_DOT_TOKEN_FILE"
pass "docker mode runs Electron attached with GS_DOT_URL and GS_DOT_TOKEN_FILE"

pull_line=$(line_of 'docker compose .* pull$' "$H/stub.log")
up_line=$(line_of 'docker compose .* up -d$' "$H/stub.log")
electron_line=$(line_of '^electron \.$' "$H/stub.log")
stop_line=$(line_of 'docker compose .* stop$' "$H/stub.log")
[ -n "$pull_line" ] || fail "launch did not run docker compose pull"
[ -n "$up_line" ] || fail "launch did not run docker compose up -d"
[ -n "$electron_line" ] || fail "launch did not run Electron"
[ -n "$stop_line" ] || fail "launch did not stop the compose stack when Electron exited"
[ "$pull_line" -lt "$up_line" ] || fail "launch must pull ($pull_line) before up ($up_line)"
[ "$up_line" -lt "$electron_line" ] || fail "launch must start the stack ($up_line) before Electron ($electron_line)"
[ "$electron_line" -lt "$stop_line" ] || fail "launch must stop the stack ($stop_line) after Electron ($electron_line)"
if grep -E '(^| )build( |$)|--build' "$H/stub.log" >/dev/null 2>&1; then
	fail "launch must never build the image"
fi
if grep -E 'docker compose .* down' "$H/stub.log" >/dev/null 2>&1; then
	fail "closing the app must stop, not remove, the containers"
fi
assert_contains "$(cat "$H/stub.log")" "docker compose" "compose command recorded"
pass "launch pulls before up, runs Electron attached and stops the stack on exit"

assert_not_contains "$out" "$SECRET" "launch stdout"
assert_not_contains "$(cat "$TMP_ROOT/err")" "$SECRET" "launch stderr"
for f in "$COMPOSE" "$H/.config/gs-transcriptor/install.env" "$ELOG" "$H/stub.log"; do
	assert_key_absent "$f" "$SECRET" "docker launch"
done
pass "launch never prints or writes the access key"

# --- Electron failure still stops the backend ---------------------------------
reset_scenario
H=$(new_home electron-fail)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu off --port 4322 --whisper-model base --engine pi </dev/null >/dev/null 2>&1
install_electron_stub "$H"
TEST_ELECTRON_EXIT=7
set +e
out=$(run_gs "$H" </dev/null 2>"$TMP_ROOT/err")
rc=$?
set -e
[ "$rc" -eq 7 ] || fail "electron failure exit code expected 7, got $rc ($out)"
stop_line=$(line_of 'docker compose .* stop$' "$H/stub.log")
electron_line=$(line_of '^electron \.$' "$H/stub.log")
[ -n "$stop_line" ] && [ -n "$electron_line" ] || fail "electron failure did not stop the stack"
[ "$electron_line" -lt "$stop_line" ] || fail "stop must run after failed Electron"
pass "Electron failure still stops the docker stack and propagates the exit code"

# --- SIGTERM stops the backend and the attached Electron ---------------------
reset_scenario
H=$(new_home signal)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu off --port 4324 --whisper-model base --engine pi </dev/null >/dev/null 2>&1
install_electron_stub "$H"
TEST_ELECTRON_SLEEP=30
env HOME="$H" PATH="$STUB_BIN:$PATH" STUB_LOG="$H/stub.log" \
	STUB_ELECTRON_LOG="$H/electron.log" STUB_ELECTRON_EXIT=0 STUB_ELECTRON_SLEEP=30 \
	STUB_OS=Linux STUB_DOCKER_DAEMON=ok STUB_COMPOSE=ok STUB_COMPOSE_DOWN=ok \
	STUB_CURL=ok STUB_NVIDIA=fail STUB_UID=1000 STUB_GID=1000 STUB_RUNNING=running \
	GS_TRANSCRIPTOR_HEALTH_TIMEOUT=5 GS_TRANSCRIPTOR_IMAGE="" \
	"$H/.local/bin/gs-transcriptor" </dev/null >"$TMP_ROOT/out" 2>"$TMP_ROOT/err" &
CLI_PID=$!
tries=0
while [ ! -f "$H/electron.log" ] && [ "$tries" -lt 100 ]; do
	sleep 0.1
	tries=$((tries + 1))
done
[ -f "$H/electron.log" ] || fail "signal test: Electron never started"
kill -TERM "$CLI_PID" 2>/dev/null || true
set +e
wait "$CLI_PID"
rc=$?
set -e
CLI_PID=""
[ "$rc" -ne 0 ] || fail "signal test: CLI should exit non-zero after SIGTERM"
stop_line=$(line_of 'docker compose .* stop$' "$H/stub.log")
[ -n "$stop_line" ] || fail "SIGTERM did not stop the docker stack"
ep=$(sed -n 's/^pid=//p' "$H/electron.log" | head -1)
if [ -n "$ep" ] && kill -0 "$ep" 2>/dev/null; then
	fail "SIGTERM left Electron pid $ep running"
fi
pass "SIGTERM stops the backend and the attached Electron"

# --- Linux GPU auto with nvidia-smi + GS_TRANSCRIPTOR_IMAGE tag override -------
reset_scenario
TEST_NVIDIA=ok
TEST_IMAGE=v1.2.3
H=$(new_home linux-gpu)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu auto --port 4323 --whisper-model small --engine pi </dev/null >/dev/null 2>&1
install_electron_stub "$H"
run_gs "$H" </dev/null >/dev/null 2>&1 || fail "linux gpu launch exited non-zero"
COMPOSE="$H/.local/share/gs-transcriptor/docker/compose.yaml"
assert_file_contains "$COMPOSE" "ghcr.io/ancientgear/gs-dot:v1.2.3-gpu" "GPU tag uses GS_TRANSCRIPTOR_IMAGE override"
assert_file_contains "$COMPOSE" "gpus: all" "GPU compose requests gpus: all"
assert_file_contains "$COMPOSE" "WHISPER_DEVICE: 'cuda'" "GPU whisper device"
assert_file_contains "$COMPOSE" "WHISPER_MODEL: 'small'" "GPU whisper model"
assert_file_contains "$COMPOSE" "WHISPER_COMPUTE_TYPE: 'float16'" "GPU compute type"
pass "GPU=auto on Linux pulls the -gpu tag with gpus: all and honors GS_TRANSCRIPTOR_IMAGE"

# --- Linux GPU auto without nvidia-smi stays CPU ------------------------------
reset_scenario
TEST_NVIDIA=fail
H=$(new_home linux-cpu-fallback)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu auto --port 4325 --whisper-model base --engine pi </dev/null >/dev/null 2>&1
install_electron_stub "$H"
run_gs "$H" </dev/null >/dev/null 2>&1 || fail "linux cpu fallback launch exited non-zero"
COMPOSE="$H/.local/share/gs-transcriptor/docker/compose.yaml"
assert_file_contains "$COMPOSE" "ghcr.io/ancientgear/gs-dot:latest" "fallback CPU image"
assert_file_not_contains "$COMPOSE" "ghcr.io/ancientgear/gs-dot:latest-gpu" "fallback must not use the GPU tag"
assert_file_not_contains "$COMPOSE" "gpus" "fallback must not request gpus"
assert_file_contains "$COMPOSE" "WHISPER_DEVICE: 'cpu'" "fallback whisper device"
pass "GPU=auto on Linux stays CPU when nvidia-smi fails"

# --- macOS: GPU always off even with --gpu on and nvidia-smi present ----------
reset_scenario
TEST_OS=Darwin
TEST_NVIDIA=ok
H=$(new_home macos)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu on --port 4473 --whisper-model small --engine pi </dev/null >/dev/null 2>&1
install_electron_stub "$H"
if ! out=$(run_gs "$H" </dev/null 2>"$TMP_ROOT/err"); then
	fail "macOS launch exited non-zero: $out $(cat "$TMP_ROOT/err")"
fi
COMPOSE="$H/.local/share/gs-transcriptor/docker/compose.yaml"
assert_file_contains "$COMPOSE" "ghcr.io/ancientgear/gs-dot:latest" "macOS CPU image"
assert_file_not_contains "$COMPOSE" "ghcr.io/ancientgear/gs-dot:latest-gpu" "macOS must never use the GPU tag"
assert_file_not_contains "$COMPOSE" "gpus" "macOS must never request gpus"
assert_file_contains "$COMPOSE" "WHISPER_DEVICE: 'cpu'" "macOS whisper device"
assert_contains "$(cat "$TMP_ROOT/err")" "GPU no disponible en Darwin" "macOS GPU notice"
pass "macOS stays CPU even with --gpu on and launches Electron attached"

# macOS foreign uid maps user: and chowns the engine volume.
HOME="$H" PATH="$STUB_BIN:$PATH" STUB_LOG="$H/stub.log" STUB_OS=Darwin \
	STUB_UID=501 STUB_GID=20 \
	sh -c '. "$1/lib/gs-transcriptor/common.sh"; . "$1/lib/gs-transcriptor/daemon.sh"; . "$1/lib/gs-transcriptor/docker.sh"; MODE=docker; GPU=off; PORT=4473; WHISPER_MODEL=small; docker_write_compose off' \
	sh "$H/.local/share/gs-transcriptor/app" || fail "docker_write_compose failed on Darwin"
assert_file_contains "$COMPOSE" 'user: "501:20"' "macOS maps the host uid for the bind dir"
assert_file_contains "$COMPOSE" "gs-transcriptor-init" "macOS chowns the engine volume for a foreign uid"
assert_file_contains "$COMPOSE" "chown -R 501:20 /home/app" "macOS init service chowns to the host gid"
assert_file_contains "$COMPOSE" "condition: service_completed_successfully" "macOS main waits for init"
pass "macOS maps a foreign host uid and chowns the volume once"

# --- Linux host uid != 1000: user mapping plus one-shot init chown -----------
reset_scenario
H=$(new_home other-uid)
run_install "$H" >/dev/null
HOME="$H" PATH="$STUB_BIN:$PATH" STUB_LOG="$H/stub.log" STUB_OS=Linux \
	STUB_UID=1234 STUB_GID=1234 \
	sh -c '. "$1/lib/gs-transcriptor/common.sh"; . "$1/lib/gs-transcriptor/daemon.sh"; . "$1/lib/gs-transcriptor/docker.sh"; MODE=docker; GPU=off; PORT=4326; WHISPER_MODEL=base; docker_write_compose off' \
	sh "$H/.local/share/gs-transcriptor/app" || fail "docker_write_compose failed for uid 1234"
COMPOSE="$H/.local/share/gs-transcriptor/docker/compose.yaml"
assert_file_contains "$COMPOSE" 'user: "1234:1234"' "uid mapping on the main service"
assert_file_contains "$COMPOSE" "gs-transcriptor-init" "one-shot init service for volume ownership"
assert_file_contains "$COMPOSE" "chown -R 1234:1234 /home/app" "init service chowns the engine volume"
assert_file_contains "$COMPOSE" "condition: service_completed_successfully" "main waits for init"
pass "Linux host uid != 1000 maps user: and chowns the named volume once"

# --- missing Electron in docker mode -----------------------------------------
reset_scenario
H=$(new_home docker-no-electron)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu off --port 4328 --whisper-model base --engine pi </dev/null >/dev/null 2>&1
set +e
out=$(run_gs "$H" </dev/null 2>"$TMP_ROOT/err")
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "docker launch without Electron should fail"
assert_eq "$(cat "$TMP_ROOT/err")" "gs-transcriptor: error: falta la app de escritorio (Electron) en $H/.local/share/gs-transcriptor/app/desktop/node_modules/.bin/electron; reinstalá con install.sh" "missing Electron error (docker)"
assert_file_absent "$H/.local/share/gs-transcriptor/docker/compose.yaml" "missing Electron must not write compose"
[ ! -f "$H/stub.log" ] || assert_not_contains "$(cat "$H/stub.log")" "docker" "missing Electron must not run docker"
pass "missing Electron fails before starting the docker backend"

# --- clear errors: stopped daemon, missing compose, missing docker -----------
reset_scenario
TEST_DOCKER_DAEMON=fail
H=$(new_home daemon-down)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu off --port 4327 --whisper-model base --engine pi </dev/null >/dev/null 2>&1
install_electron_stub "$H"
set +e
out=$(run_gs "$H" </dev/null 2>"$TMP_ROOT/err")
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "launch with a stopped docker daemon should fail"
assert_eq "$(cat "$TMP_ROOT/err")" "gs-transcriptor: error: el daemon de Docker no está corriendo (arrancá Docker e intentá de nuevo)" "stopped docker daemon error"
assert_file_absent "$H/.local/share/gs-transcriptor/docker/compose.yaml" "stopped daemon must not write compose"
[ ! -e "$H/electron.log" ] || fail "stopped docker daemon must not run Electron"

reset_scenario
TEST_COMPOSE=fail
H=$(new_home compose-missing)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu off --port 4329 --whisper-model base --engine pi </dev/null >/dev/null 2>&1
install_electron_stub "$H"
set +e
out=$(run_gs "$H" </dev/null 2>"$TMP_ROOT/err")
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "launch without docker compose should fail"
assert_eq "$(cat "$TMP_ROOT/err")" "gs-transcriptor: error: falta Docker Compose v2 ('docker compose')" "missing docker compose error"
[ ! -e "$H/electron.log" ] || fail "missing docker compose must not run Electron"

reset_scenario
H=$(new_home no-docker)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu off --port 4330 --whisper-model base --engine pi </dev/null >/dev/null 2>&1
install_electron_stub "$H"
MINBIN="$TMP_ROOT/minbin"
mkdir -p "$MINBIN"
ln -s "$(command -v dirname)" "$MINBIN/dirname"
ln -s "$(command -v readlink)" "$MINBIN/readlink"
set +e
out=$(HOME="$H" XDG_CONFIG_HOME="$H/.config" PATH="$MINBIN" "$H/.local/bin/gs-transcriptor" </dev/null 2>&1)
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "launch without docker should fail"
assert_eq "$out" "gs-transcriptor: error: falta docker (necesitás Docker instalado para el modo docker)" "missing docker error"
pass "missing docker, missing compose and a stopped daemon give exact Spanish errors"

# --- uninstall keeps data without --purge and removes it with --purge --------
reset_scenario
H=$(new_home uninstall-docker)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu off --port 4331 --whisper-model base --engine pi </dev/null >/dev/null 2>&1
install_electron_stub "$H"
BIND_DIR="$H/.config/gs-transcriptor/docker"
mkdir -p "$BIND_DIR"
chmod 700 "$BIND_DIR"
SECRET="docker-uninstall-secret"
printf '%s\n' "$SECRET" >"$BIND_DIR/token"
chmod 600 "$BIND_DIR/token"
run_gs "$H" </dev/null >/dev/null 2>&1 || fail "docker launch before uninstall failed"
if ! out=$(run_gs "$H" --uninstall 2>&1); then
	fail "--uninstall exited non-zero in docker mode: $out"
fi
assert_file_contains "$H/stub.log" "down --volumes" "uninstall runs compose down --volumes"
assert_file_absent "$H/.local/share/gs-transcriptor/docker" "uninstall left the generated compose dir"
[ -f "$BIND_DIR/token" ] || fail "non-purge uninstall removed the docker config dir"
assert_not_contains "$out" "$SECRET" "uninstall output"
assert_contains "$out" "desinstalado" "uninstall output"
assert_contains "$out" "se conserva" "non-purge uninstall says what was kept"
pass "uninstall removes volumes and the generated compose dir, keeping the bind dir"

# --uninstall --purge removes the docker bind dir and leaves ~/.config/gs-dot alone
reset_scenario
H=$(new_home purge-docker)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu off --port 4332 --whisper-model base --engine pi </dev/null >/dev/null 2>&1
mkdir -p "$H/.config/gs-transcriptor/docker" "$H/.config/gs-dot"
chmod 700 "$H/.config/gs-transcriptor/docker"
SECRET="docker-purge-secret"
printf '%s\n' "$SECRET" >"$H/.config/gs-transcriptor/docker/token"
chmod 600 "$H/.config/gs-transcriptor/docker/token"
printf 'unrelated\n' >"$H/.config/gs-dot/token"
if ! out=$(run_gs "$H" --uninstall --purge 2>&1); then
	fail "--uninstall --purge exited non-zero in docker mode: $out"
fi
[ ! -e "$H/.config/gs-transcriptor" ] || fail "--uninstall --purge left the config dir"
[ -f "$H/.config/gs-dot/token" ] || fail "--uninstall --purge removed unrelated ~/.config/gs-dot in docker mode"
assert_contains "$out" "clave de acceso" "docker purge mentions the access key"
assert_not_contains "$out" "$SECRET" "docker purge output"
pass "--uninstall --purge removes the docker bind dir and leaves ~/.config/gs-dot"

# --- docker_remove keeps compose and prints the finish command on failure ----
reset_scenario
H=$(new_home docker-remove-fail)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu off --port 4333 --whisper-model base --engine pi </dev/null >/dev/null 2>&1
install_electron_stub "$H"
run_gs "$H" </dev/null >/dev/null 2>&1 || fail "docker launch before remove failure failed"
COMPOSE="$H/.local/share/gs-transcriptor/docker/compose.yaml"
for mode in daemon down; do
	reset_scenario
	if [ "$mode" = daemon ]; then TEST_DOCKER_DAEMON=fail; else TEST_COMPOSE_DOWN=fail; fi
	set +e
	out=$(run_gs "$H" --uninstall 2>&1)
	rc=$?
	set -e
	[ "$rc" -ne 0 ] || fail "uninstall should fail when docker is $mode: $out"
	assert_contains "$out" "docker compose -p gs-transcriptor -f $COMPOSE down --volumes" "docker_remove hint ($mode)"
	[ -f "$COMPOSE" ] && [ -d "$H/.local/share/gs-transcriptor/app" ] || fail "docker remove failure ($mode) deleted compose or app"
done
pass "docker_remove keeps compose and prints the finish command when Docker is unavailable or down fails"

# --- T2: a second launch while the stack is running does not stop it --------
reset_scenario
H=$(new_home docker-second-launch)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu off --port 4334 --whisper-model base --engine pi </dev/null >/dev/null 2>&1
install_electron_stub "$H"
BIND_DIR="$H/.config/gs-transcriptor/docker"
mkdir -p "$BIND_DIR"
chmod 700 "$BIND_DIR"
printf 'second-launch-secret\n' >"$BIND_DIR/token"
chmod 600 "$BIND_DIR/token"
: >"$H/docker.running"
if ! out=$(run_gs "$H" </dev/null 2>"$TMP_ROOT/err"); then
	fail "second docker launch exited non-zero: $out $(cat "$TMP_ROOT/err")"
fi
[ -f "$H/docker.running" ] || fail "second launch removed/stopped the pre-running container"
if grep -E 'docker compose .* stop$' "$H/stub.log" >/dev/null 2>&1; then
	fail "second launch stopped the pre-running docker stack"
fi
grep -F 'electron .' "$H/stub.log" >/dev/null 2>&1 || fail "second launch did not run Electron"
assert_not_contains "$out" "contenedor detenido" "second launch stop message"
pass "second docker launch attaches to a pre-running stack and leaves it running on exit"

# --- R4-002: health timeout after up stops the stack this launch started ----
reset_scenario
H=$(new_home health-fail)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu off --port 4335 --whisper-model base --engine pi </dev/null >/dev/null 2>&1
install_electron_stub "$H"
TEST_CURL=fail
TEST_HEALTH_TIMEOUT=1
if run_gs "$H" </dev/null 2>"$TMP_ROOT/err"; then fail "docker launch with failing health should fail"; fi
[ -n "$(line_of 'docker compose .* stop$' "$H/stub.log")" ] || fail "health timeout after up left the docker stack running"
assert_file_absent "$H/docker.running" "health timeout did not stop the stack"
pass "a health timeout after docker compose up stops the stack"

# --- R4-001: overlapping launches serialize up and stop only on the last exit -
reset_scenario
H=$(new_home overlap)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu off --port 4336 --whisper-model base --engine pi </dev/null >/dev/null 2>&1
install_electron_stub "$H"
TEST_UP_SLEEP=1 TEST_ELECTRON_SLEEP=1 run_gs "$H" </dev/null >/dev/null 2>&1 &
A=$!
sleep 0.2
TEST_UP_SLEEP=1 TEST_ELECTRON_SLEEP=4 run_gs "$H" </dev/null >/dev/null 2>&1 &
B=$!
wait "$A" || fail "first overlapping launch failed"
grep -E 'docker compose .* stop$' "$H/stub.log" >/dev/null 2>&1 && fail "first launch stopped the stack while another launcher was still running"
wait "$B" || fail "second overlapping launch failed"
[ "$(grep -cE 'docker compose .* up -d$' "$H/stub.log" || true)" -eq 1 ] || fail "overlapping launches both ran docker compose up"
[ ! -f "$H/docker.running" ] || fail "last launcher did not stop the docker stack"
pass "overlapping launches serialize up and stop only when the last launcher exits"

# --- R3-001 (review-45a788da733d77ae): stale locks are recovered atomically --
# Linux: flock(1) is released by the kernel when its holder dies; a leftover
# lock file is harmless.
reset_scenario
H=$(new_home stale-flock)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu off --port 4337 --whisper-model base --engine pi </dev/null >/dev/null 2>&1
install_electron_stub "$H"
mkdir -p "$H/.local/share/gs-transcriptor/run"
: >"$H/.local/share/gs-transcriptor/run/docker.flock"
started=$(date +%s)
run_gs "$H" </dev/null >/dev/null 2>"$TMP_ROOT/err" || fail "launch with a leftover flock file failed: $(cat "$TMP_ROOT/err")"
[ $(( $(date +%s) - started )) -lt 20 ] || fail "leftover flock file made the launch wait"
pass "a leftover flock file does not block a launch"

# Portable fallback (no flock, e.g. macOS): the lock is a symlink to its owner
# pid; a dead owner's lock is reaped by one contender at a time.
reset_scenario
H=$(new_home stale-link)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu off --port 4338 --whisper-model base --engine pi </dev/null >/dev/null 2>&1
install_electron_stub "$H"
mkdir -p "$H/.local/share/gs-transcriptor/run"
ln -s 999999 "$H/.local/share/gs-transcriptor/run/docker.lock"
started=$(date +%s)
GS_TRANSCRIPTOR_NO_FLOCK=1 run_gs "$H" </dev/null >/dev/null 2>"$TMP_ROOT/err" || fail "launch with a stale lock failed: $(cat "$TMP_ROOT/err")"
[ $(( $(date +%s) - started )) -lt 20 ] || fail "stale docker lock made the launch wait for the timeout"
[ ! -e "$H/.local/share/gs-transcriptor/run/docker.lock" ] && [ ! -L "$H/.local/share/gs-transcriptor/run/docker.lock" ] || fail "stale docker lock left behind"
pass "a docker lock left by a dead launcher is recovered"

reset_scenario
H=$(new_home stale-race)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu off --port 4339 --whisper-model base --engine pi </dev/null >/dev/null 2>&1
install_electron_stub "$H"
mkdir -p "$H/.local/share/gs-transcriptor/run"
ln -s 999999 "$H/.local/share/gs-transcriptor/run/docker.lock"
GS_TRANSCRIPTOR_NO_FLOCK=1 TEST_UP_SLEEP=1 TEST_ELECTRON_SLEEP=2 run_gs "$H" </dev/null >/dev/null 2>&1 &
A=$!
GS_TRANSCRIPTOR_NO_FLOCK=1 TEST_UP_SLEEP=1 TEST_ELECTRON_SLEEP=2 run_gs "$H" </dev/null >/dev/null 2>&1 &
B=$!
wait "$A" || fail "first launch after a stale lock failed"
wait "$B" || fail "second launch after a stale lock failed"
[ "$(grep -cE 'docker compose .* up -d$' "$H/stub.log" || true)" -eq 1 ] || fail "two launchers took over the same stale lock and both ran up"
pass "only one launcher takes over a stale lock"

reset_scenario
H=$(new_home stale-reap)
run_install "$H" >/dev/null
run_gs "$H" --reconfigure --mode docker --gpu off --port 4340 --whisper-model base --engine pi </dev/null >/dev/null 2>&1
install_electron_stub "$H"
R="$H/.local/share/gs-transcriptor/run"
mkdir -p "$R"; ln -s 999999 "$R/docker.lock"; ln -s 999998 "$R/docker.reap"
started=$(date +%s)
if GS_TRANSCRIPTOR_NO_FLOCK=1 run_gs "$H" </dev/null >/dev/null 2>"$TMP_ROOT/err"; then fail "a stale reap link should stop the launch"; fi
assert_eq "$(cat "$TMP_ROOT/err")" "gs-transcriptor: error: quedó un bloqueo de una instancia que se cerró de golpe; borrá $R/docker.reap y $R/docker.lock y volvé a abrir la app" "stale reap message"
[ $(( $(date +%s) - started )) -lt 20 ] || fail "stale reap link made the launch wait"
[ -L "$R/docker.reap" ] || fail "a stale reap link must not be removed automatically"
[ -z "$(line_of 'docker compose .* up -d$' "$H/stub.log")" ] || fail "launch ran up despite a stale reap link"
pass "a reap link left by a crashed reaper is reported, never removed"

printf 'all tests passed\n'
