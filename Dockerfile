# GS Dot transcriptor: FastAPI + faster-whisper + the Pi RPC engine + the
# sign-in helper + the web UI, in one portable container (S4).
#
# Portable mode: **nothing of the host's credentials is mounted or copied**. The
# container owns its engine home (a volume) and its sign-ins, created from the
# dot's «Cuentas» view through Pi's ModelRuntime over the same auth.json the RPC
# engine reads. The daemon's access key lives in a host bind mount so the
# desktop app can read it (see compose.yaml and README).
#
# Stages:
#   runtime (default)  CPU Whisper.
#   gpu                the same image plus CTranslate2's CUDA libraries from pip;
#                      opt-in with the `gpu` compose profile and
#                      nvidia-container-toolkit on the host (see README).

FROM node:24-bookworm-slim AS node

FROM python:3.12-slim-bookworm AS runtime
ARG GENTLE_SHELL_VERSION=5.1.0
# The unprivileged user the whole thing runs as. Build with
# --build-arg GS_DOT_UID=$(id -u) so the bind-mounted config dir, owned by *your*
# host user, is writable inside; scripts/gs-dot.sh docker up passes it.
ARG GS_DOT_UID=1000

# Node 24 for the Pi engine and the sign-in helper.
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
	&& ln -s /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
	&& apt-get update \
	&& apt-get install -y --no-install-recommends ca-certificates git tini \
	&& rm -rf /var/lib/apt/lists/*

# The engine: gentle-shell, plus the Pi CLI it wraps. The sign-in helper imports
# *this* SDK (GS_DOT_PI_SDK below) instead of a second copy, and it is the exact
# version gentle-shell bundles, so the helper and the engine agree on auth.json.
RUN npm install -g "gentle-pi@${GENTLE_SHELL_VERSION}" \
	&& PI_VERSION="$(node -p "require('/usr/local/lib/node_modules/gentle-pi/node_modules/@earendil-works/pi-coding-agent/package.json').version" 2>/dev/null || echo latest)" \
	&& npm install -g "@earendil-works/pi-coding-agent@${PI_VERSION}" \
	&& npm cache clean --force

WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/app backend/app
COPY web web
# Only the helper's sources: its one dependency is the global Pi SDK above.
COPY auth-helper/src auth-helper/src
COPY auth-helper/package.json auth-helper/package.json
COPY docker/entrypoint.sh /usr/local/bin/gs-dot-entrypoint

# Unprivileged runtime user; /home/app (engine home, models, caches) is a volume.
RUN useradd --create-home --uid "${GS_DOT_UID}" app \
	&& chmod 0755 /usr/local/bin/gs-dot-entrypoint
USER app
# GS_DOT_VPS=1 keeps the access key out of any log even if somebody runs this
# with a TTY (the daemon already detects Docker); only the key *path* is logged.
ENV HOME=/home/app \
	GS_DOT_HOST=0.0.0.0 \
	GS_DOT_PORT=4318 \
	GS_DOT_VPS=1 \
	GS_DOT_ENGINE_HOME=/home/app/.gentle-shell/agent \
	GS_DOT_PI_SDK=/usr/local/lib/node_modules/@earendil-works/pi-coding-agent \
	TRANSLATOR=pi \
	TRANSLATOR_CMD=pi \
	WEB_DIR=/app/web \
	PYTHONUNBUFFERED=1 \
	HF_HOME=/home/app/.cache/huggingface
WORKDIR /app/backend
EXPOSE 4318
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:4318/health').status==200 else 1)"
ENTRYPOINT ["tini", "--", "gs-dot-entrypoint"]

# GPU: the same runtime plus the CUDA libraries faster-whisper/CTranslate2 needs,
# from pip (no system CUDA, no CUDA base image). app/stt/cuda_libs.py preloads
# them with ctypes, so LD_LIBRARY_PATH stays untouched.
FROM runtime AS gpu
USER root
# Absolute paths: the runtime stage ends with WORKDIR /app/backend and does not ship this file.
COPY backend/requirements-gpu.txt /tmp/requirements-gpu.txt
RUN pip install --no-cache-dir -r /tmp/requirements-gpu.txt && rm /tmp/requirements-gpu.txt
USER app
ENV WHISPER_DEVICE=cuda
