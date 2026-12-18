#!/bin/sh
# Docker mode tests for gs-transcriptor (T3). POSIX sh, no external runner.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
unset XDG_CONFIG_HOME GS_TRANSCRIPTOR_HOME GS_TRANSCRIPTOR_BIN_DIR GS_TRANSCRIPTOR_REPO GS_TRANSCRIPTOR_REF GS_TRANSCRIPTOR_IMAGE || true
TMP_ROOT=$(mktemp -d -t gs-transcriptor-docker-tests.XXXXXX)
STUB_BIN="$TMP_ROOT/stub-bin"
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
assert_key_absent() {
	if [ -f "$1" ] && grep -F -- "$2" "$1" >/dev/null 2>&1; then
		fail "$3: access key leaked in $1"
	fi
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
	TEST_HEALTH_TIMEOUT=60
	TEST_IMAGE=""
}

run_gs() {
	home=$1
	shift
	HOME="$home" \
	PATH="$STUB_BIN:$PATH" \
	STUB_LOG="$home/stub.log" \
	STUB_OS="${TEST_OS:-Linux}" \
	STUB_DOCKER_DAEMON="${TEST_DOCKER_DAEMON:-ok}" \
	STUB_COMPOSE="${TEST_COMPOSE:-ok}" \
	STUB_COMPOSE_DOWN="${TEST_COMPOSE_DOWN:-ok}" \
	STUB_CURL="${TEST_CURL:-ok}" \
	STUB_NVIDIA="${TEST_NVIDIA:-fail}" \
	STUB_UID="${TEST_UID:-1000}" \
	STUB_GID="${TEST_GID:-1000}" \
	STUB_RUNNING="${TEST_RUNNING:-running}" \
	GS_TRANSCRIPTOR_HEALTH_TIMEOUT="${TEST_HEALTH_TIMEOUT:-60}" \
	GS_TRANSCRIPTOR_IMAGE="${TEST_IMAGE:-}" \
	"$home/.local/bin/gs-transcriptor" "$@"
}

setup_docker() {
	home=$1
	shift
	run_gs "$home" setup --mode docker "$@" </dev/null >/dev/null 2>&1 || fail "setup failed for $home"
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
      [ "${STUB_RUNNING:-running}" = running ] && printf '0123456789ab\n'
      exit 0
      ;;
    *" down "*)
      [ "${STUB_COMPOSE_DOWN:-ok}" = ok ] || exit 1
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

# --- Linux CPU: compose shape, start order, key handling, status/logs/stop/remove
H=$(new_home linux-cpu)
run_install "$H" >/dev/null
setup_docker "$H" --gpu off --port 4321 --whisper-model base --engine pi
SECRET="super-secret-token-docker-cpu-123"
mkdir -p "$H/.config/gs-transcriptor/docker"
chmod 700 "$H/.config/gs-transcriptor/docker"
printf '%s\n' "$SECRET" >"$H/.config/gs-transcriptor/docker/token"
chmod 600 "$H/.config/gs-transcriptor/docker/token"

if ! out=$(run_gs "$H" start 2>"$TMP_ROOT/err"); then
	fail "linux cpu start exited non-zero: $out $(cat "$TMP_ROOT/err")"
fi
COMPOSE="$H/.local/share/gs-transcriptor/docker/compose.yaml"
BIND_DIR="$H/.config/gs-transcriptor/docker"
[ -f "$COMPOSE" ] || fail "start did not write $COMPOSE"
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

pull_line=$(grep -n ' pull$' "$H/stub.log" 2>/dev/null | head -1 | cut -d: -f1)
up_line=$(grep -n ' up -d' "$H/stub.log" 2>/dev/null | head -1 | cut -d: -f1)
[ -n "$pull_line" ] || fail "start did not run docker compose pull"
[ -n "$up_line" ] || fail "start did not run docker compose up -d"
[ "$pull_line" -lt "$up_line" ] || fail "start must pull ($pull_line) before up ($up_line)"
if grep -E '(^| )build( |$)|--build' "$H/stub.log" >/dev/null 2>&1; then
	fail "start must never build the image"
fi
assert_contains "$out" "$BIND_DIR/token" "non-TTY start output shows the key path"
assert_not_contains "$out" "$SECRET" "non-TTY start output"
assert_not_contains "$(cat "$TMP_ROOT/err")" "$SECRET" "non-TTY start stderr"
for f in "$COMPOSE" "$H/.config/gs-transcriptor/install.env" "$H/stub.log"; do
	assert_key_absent "$f" "$SECRET" "docker mode"
done
pass "start pulls before up, never builds, and never prints or writes the key"

out=$(run_gs "$H" status)
assert_not_contains "$out" "$SECRET" "status output"
assert_contains "$out" "modo: docker" "status"
assert_contains "$out" "puerto: 4321" "status"
assert_contains "$out" "gpu: off (CPU)" "status"
assert_contains "$out" "contenedor: corriendo" "status"
assert_contains "$out" "health: ok (http://127.0.0.1:4321/health)" "status"
pass "status shows container state, health, mode, port and GPU"

out=$(run_gs "$H" logs)
assert_not_contains "$out" "$SECRET" "logs output"
assert_file_contains "$H/stub.log" "logs -f --tail 100" "logs follows compose logs"
pass "logs follows docker compose logs"

out=$(run_gs "$H" stop)
assert_not_contains "$out" "$SECRET" "stop output"
assert_contains "$out" "detenido" "stop output"
assert_file_contains "$H/stub.log" " down" "stop runs compose down"
if grep -E 'docker compose .* down' "$H/stub.log" | grep -q -- '--volumes'; then
	fail "stop must not remove volumes"
fi
[ -f "$COMPOSE" ] || fail "stop removed the generated compose file"
[ -f "$BIND_DIR/token" ] || fail "stop removed the docker config dir"
pass "stop runs compose down and keeps volumes and data"

if ! out=$(run_gs "$H" uninstall 2>&1); then
	fail "uninstall exited non-zero in docker mode: $out"
fi
assert_file_contains "$H/stub.log" "down --volumes" "remove runs compose down --volumes"
assert_file_absent "$H/.local/share/gs-transcriptor/docker" "docker_remove"
[ -f "$BIND_DIR/token" ] || fail "non-purge uninstall removed the docker config dir"
assert_not_contains "$out" "$SECRET" "uninstall output"
assert_contains "$out" "desinstalado" "uninstall output"
pass "uninstall removes volumes and the generated compose dir (docker_remove)"

# R4-002: docker_remove keeps compose and prints how to finish if Docker is down or down fails
reset_scenario
H=$(new_home docker-remove-fail)
run_install "$H" >/dev/null
setup_docker "$H" --gpu off --port 4329 --whisper-model base --engine pi
run_gs "$H" start >/dev/null 2>&1 || fail "start before docker remove failure"
COMPOSE="$H/.local/share/gs-transcriptor/docker/compose.yaml"
for mode in daemon down; do
	reset_scenario
	if [ "$mode" = daemon ]; then TEST_DOCKER_DAEMON=fail; else TEST_COMPOSE_DOWN=fail; fi
	set +e; out=$(run_gs "$H" uninstall 2>&1); rc=$?; set -e
	[ "$rc" -ne 0 ] || fail "uninstall should fail when docker is $mode: $out"
	assert_contains "$out" "docker compose -p gs-transcriptor -f $COMPOSE down --volumes" "docker_remove hint ($mode)"
	[ -f "$COMPOSE" ] && [ -d "$H/.local/share/gs-transcriptor/app" ] || fail "docker remove failure ($mode) deleted compose or app"
done
reset_scenario
pass "docker_remove keeps compose and prints the finish command when Docker is unavailable or down fails"

# --- Linux GPU auto with nvidia-smi + GS_TRANSCRIPTOR_IMAGE tag override
reset_scenario
TEST_NVIDIA=ok
TEST_IMAGE=v1.2.3
H=$(new_home linux-gpu)
run_install "$H" >/dev/null
setup_docker "$H" --gpu auto --port 4322 --whisper-model small --engine pi
if ! run_gs "$H" start >/dev/null 2>"$TMP_ROOT/err"; then
	fail "linux gpu start exited non-zero: $(cat "$TMP_ROOT/err")"
fi
COMPOSE="$H/.local/share/gs-transcriptor/docker/compose.yaml"
assert_file_contains "$COMPOSE" "ghcr.io/ancientgear/gs-dot:v1.2.3-gpu" "GPU tag uses GS_TRANSCRIPTOR_IMAGE override"
assert_file_contains "$COMPOSE" "gpus: all" "GPU compose requests gpus: all"
assert_file_contains "$COMPOSE" "WHISPER_DEVICE: 'cuda'" "GPU whisper device"
assert_file_contains "$COMPOSE" "WHISPER_MODEL: 'small'" "GPU whisper model"
assert_file_contains "$COMPOSE" "WHISPER_COMPUTE_TYPE: 'float16'" "GPU compute type"
pass "GPU=auto on Linux pulls the -gpu tag with gpus: all and honors GS_TRANSCRIPTOR_IMAGE"

# --- Linux GPU auto without nvidia-smi stays CPU
reset_scenario
TEST_NVIDIA=fail
H=$(new_home linux-cpu-fallback)
run_install "$H" >/dev/null
setup_docker "$H" --gpu auto --port 4323 --whisper-model base --engine pi
run_gs "$H" start >/dev/null 2>&1 || fail "linux cpu fallback start exited non-zero"
COMPOSE="$H/.local/share/gs-transcriptor/docker/compose.yaml"
assert_file_contains "$COMPOSE" "ghcr.io/ancientgear/gs-dot:latest" "fallback CPU image"
assert_file_not_contains "$COMPOSE" "ghcr.io/ancientgear/gs-dot:latest-gpu" "fallback must not use the GPU tag"
assert_file_not_contains "$COMPOSE" "gpus" "fallback must not request gpus"
assert_file_contains "$COMPOSE" "WHISPER_DEVICE: 'cpu'" "fallback whisper device"
pass "GPU=auto on Linux stays CPU when nvidia-smi fails"

# --- macOS: GPU always off even with --gpu on and nvidia-smi present
reset_scenario
TEST_OS=Darwin
TEST_NVIDIA=ok
H=$(new_home macos)
run_install "$H" >/dev/null
setup_docker "$H" --gpu on --port 4473 --whisper-model small --engine pi
if ! out=$(run_gs "$H" start 2>"$TMP_ROOT/err"); then
	fail "macOS start exited non-zero: $out $(cat "$TMP_ROOT/err")"
fi
COMPOSE="$H/.local/share/gs-transcriptor/docker/compose.yaml"
assert_file_contains "$COMPOSE" "ghcr.io/ancientgear/gs-dot:latest" "macOS CPU image"
assert_file_not_contains "$COMPOSE" "ghcr.io/ancientgear/gs-dot:latest-gpu" "macOS must never use the GPU tag"
assert_file_not_contains "$COMPOSE" "gpus" "macOS must never request gpus"
assert_file_contains "$COMPOSE" "WHISPER_DEVICE: 'cpu'" "macOS whisper device"
assert_contains "$(cat "$TMP_ROOT/err")" "GPU no disponible en Darwin" "macOS GPU notice"
# On macOS the host bind mount keeps the host uid, so a host uid != 1000 gets
# the same user mapping and volume chown as Linux (the image runs as uid 1000).
HOME="$H" PATH="$STUB_BIN:$PATH" STUB_LOG="$H/stub.log" STUB_OS=Darwin \
	STUB_UID=501 STUB_GID=20 \
	sh -c '. "$1/lib/gs-transcriptor/common.sh"; . "$1/lib/gs-transcriptor/daemon.sh"; . "$1/lib/gs-transcriptor/docker.sh"; MODE=docker; GPU=off; PORT=4473; WHISPER_MODEL=small; docker_write_compose off' \
	sh "$H/.local/share/gs-transcriptor/app" || fail "docker_write_compose failed on Darwin"
assert_file_contains "$COMPOSE" 'user: "501:20"' "macOS maps the host uid for the bind dir"
assert_file_contains "$COMPOSE" "gs-transcriptor-init" "macOS chowns the engine volume for a foreign uid"
assert_file_contains "$COMPOSE" "chown -R 501:20 /home/app" "macOS init service chowns to the host gid"
assert_file_contains "$COMPOSE" "condition: service_completed_successfully" "macOS main waits for init"
pass "macOS stays CPU even with --gpu on and maps a foreign host uid"

# --- Linux host uid != 1000: user mapping plus one-shot init chown
reset_scenario
TEST_UID=1234
TEST_GID=1234
H=$(new_home other-uid)
run_install "$H" >/dev/null
HOME="$H" PATH="$STUB_BIN:$PATH" STUB_LOG="$H/stub.log" STUB_OS=Linux \
	STUB_UID=1234 STUB_GID=1234 \
	sh -c '. "$1/lib/gs-transcriptor/common.sh"; . "$1/lib/gs-transcriptor/daemon.sh"; . "$1/lib/gs-transcriptor/docker.sh"; MODE=docker; GPU=off; PORT=4325; WHISPER_MODEL=base; docker_write_compose off' \
	sh "$H/.local/share/gs-transcriptor/app" || fail "docker_write_compose failed for uid 1234"
COMPOSE="$H/.local/share/gs-transcriptor/docker/compose.yaml"
assert_file_contains "$COMPOSE" 'user: "1234:1234"' "uid mapping on the main service"
assert_file_contains "$COMPOSE" "gs-transcriptor-init" "one-shot init service for volume ownership"
assert_file_contains "$COMPOSE" "chown -R 1234:1234 /home/app" "init service chowns the engine volume"
assert_file_contains "$COMPOSE" "condition: service_completed_successfully" "main waits for init"
pass "Linux host uid != 1000 maps user: and chowns the named volume once"

# --- clear errors: stopped daemon, missing compose, missing docker
reset_scenario
TEST_DOCKER_DAEMON=fail
H=$(new_home daemon-down)
run_install "$H" >/dev/null
setup_docker "$H" --gpu off --port 4326 --whisper-model base --engine pi
set +e
out=$(run_gs "$H" start 2>"$TMP_ROOT/err")
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "start with a stopped docker daemon should fail"
assert_eq "$(cat "$TMP_ROOT/err")" "gs-transcriptor: error: el daemon de Docker no está corriendo (arrancá Docker e intentá de nuevo)" "stopped docker daemon error"
assert_file_absent "$H/.local/share/gs-transcriptor/docker/compose.yaml" "stopped daemon must not write compose"

reset_scenario
TEST_COMPOSE=fail
H=$(new_home compose-missing)
run_install "$H" >/dev/null
setup_docker "$H" --gpu off --port 4327 --whisper-model base --engine pi
set +e
out=$(run_gs "$H" start 2>"$TMP_ROOT/err")
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "start without docker compose should fail"
assert_eq "$(cat "$TMP_ROOT/err")" "gs-transcriptor: error: falta Docker Compose v2 ('docker compose')" "missing docker compose error"

reset_scenario
H=$(new_home no-docker)
run_install "$H" >/dev/null
setup_docker "$H" --gpu off --port 4328 --whisper-model base --engine pi
MINBIN="$TMP_ROOT/minbin"
mkdir -p "$MINBIN"
ln -s "$(command -v dirname)" "$MINBIN/dirname"
ln -s "$(command -v readlink)" "$MINBIN/readlink"
set +e
out=$(HOME="$H" PATH="$MINBIN" "$H/.local/bin/gs-transcriptor" start 2>&1)
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "start without docker should fail"
assert_eq "$out" "gs-transcriptor: error: falta docker (necesitás Docker instalado para el modo docker)" "missing docker error"
pass "missing docker, missing compose and a stopped daemon give exact Spanish errors"

printf 'all tests passed\n'
