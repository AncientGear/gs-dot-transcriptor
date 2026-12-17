# shellcheck shell=sh
# Docker mode (S4, S5, T3). These stubs are replaced by T3 with the GHCR image.

docker_start() {
	printf 'gs-dot: modo docker todavía no implementado\n' >&2
	exit 2
}

docker_stop() {
	printf 'gs-dot: modo docker todavía no implementado\n' >&2
	exit 2
}

docker_status() {
	printf 'gs-dot: modo docker todavía no implementado\n' >&2
	exit 2
}

docker_logs() {
	printf 'gs-dot: modo docker todavía no implementado\n' >&2
	exit 2
}

docker_remove() {
	return 0
}
