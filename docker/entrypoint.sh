#!/bin/sh
# Seed the engine's sign-ins from the host, then start the server.
#
# The host auth.json is mounted read-only at /run/secrets/pi-auth.json. We copy
# it into the container home so Pi can refresh OAuth tokens there without ever
# writing to your host file. A newer host file replaces the container copy.
set -eu

AGENT_HOME="${HOME}/.gentle-shell/agent"
mkdir -p "$AGENT_HOME"
chmod 700 "${HOME}/.gentle-shell" "$AGENT_HOME"

if [ -f /run/secrets/pi-auth.json ]; then
	if [ ! -f "$AGENT_HOME/auth.json" ] || [ /run/secrets/pi-auth.json -nt "$AGENT_HOME/auth.json" ]; then
		cp /run/secrets/pi-auth.json "$AGENT_HOME/auth.json"
		chmod 600 "$AGENT_HOME/auth.json"
		echo "gs-dot: copied engine sign-ins from the host"
	fi
elif [ "${TRANSLATOR:-pi}" = "pi" ] && [ ! -f "$AGENT_HOME/auth.json" ]; then
	echo "gs-dot: warning: no engine sign-ins (mount your auth.json, see README); translation will fail" >&2
fi

exec python -m app.main
