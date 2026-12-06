# GS Dot transcriptor: FastAPI + faster-whisper + Gentle Shell (Pi) as the translation engine.
# Same shape as Gentle Dot: one container, the agent engine runs as a child process in RPC mode.

FROM node:24-bookworm-slim AS node

FROM python:3.12-slim-bookworm
ARG GENTLE_SHELL_VERSION=5.1.0

# Node 24 for Gentle Shell / Pi.
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
	&& ln -s /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
	&& apt-get update \
	&& apt-get install -y --no-install-recommends ca-certificates git tini \
	&& rm -rf /var/lib/apt/lists/*

# The engine: gentle-shell, plus pi itself on PATH (its first run looks for it).
RUN npm install -g "gentle-pi@${GENTLE_SHELL_VERSION}" \
	&& PI_VERSION="$(node -p "require('/usr/local/lib/node_modules/gentle-pi/node_modules/@earendil-works/pi-coding-agent/package.json').version" 2>/dev/null || echo latest)" \
	&& npm install -g "@earendil-works/pi-coding-agent@${PI_VERSION}" \
	&& npm cache clean --force

WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/app backend/app
COPY web web
COPY docker/entrypoint.sh /usr/local/bin/gs-dot-entrypoint

# Unprivileged runtime user; its home (sign-ins, Whisper models) is a volume.
RUN useradd --create-home --uid 1000 app && chmod 0755 /usr/local/bin/gs-dot-entrypoint
USER app
ENV HOME=/home/app \
	GS_DOT_HOST=0.0.0.0 \
	GS_DOT_PORT=4318 \
	WEB_DIR=/app/web \
	PYTHONUNBUFFERED=1 \
	HF_HOME=/home/app/.cache/huggingface
WORKDIR /app/backend
EXPOSE 4318
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:4318/health').status==200 else 1)"
ENTRYPOINT ["tini", "--", "gs-dot-entrypoint"]
