# The call loop's two images, built from the repository root:
#
#   docker build -f apps/voice-worker/Dockerfile --target server -t calevate/voice-worker .
#       our own server (`compose.voice.yml`): many calls in one process
#   docker build -f apps/voice-worker/Dockerfile -t calevate/voice-worker-cloud .
#       Pipecat Cloud: one call in one process, on their base image
#
# `cloud` is last because Pipecat Cloud builds the last stage and takes no `--target`
# (`pcc-deploy.toml`). Every base below is a multi-architecture index pinned by digest: our
# servers are amd64 and Pipecat Cloud's Mumbai region is arm64.

# syntax=docker/dockerfile:1

# --- what both install ------------------------------------------------------------------------
FROM ghcr.io/astral-sh/uv:0.9.30-python3.12-bookworm-slim@sha256:e5b65587bce7de595f299855d7385fe7fca39b8a74baa261ba1b7147afa78e58 AS builder
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src/apps/voice-worker
# The manifests first, so a change to our code does not install everything again.
COPY packages/shared/pyproject.toml /src/packages/shared/pyproject.toml
COPY apps/voice-worker/pyproject.toml apps/voice-worker/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-package calevate-shared

# --- our own server ------------------------------------------------------------------------------
FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df AS server
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 10001 calevate
COPY --from=builder /opt/venv /opt/venv
WORKDIR /srv/voice-worker
COPY packages/shared/src/calevate_shared /srv/shared/calevate_shared
COPY apps/voice-worker/voice_worker voice_worker
COPY apps/voice-worker/serve.py serve.py
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/srv/shared \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Kolkata
USER calevate
EXPOSE 8080
# Python itself and not a shell, so SIGTERM reaches the process that drains on it.
CMD ["python", "serve.py"]

# --- Pipecat Cloud -------------------------------------------------------------------------------
# Their image holds the program that takes the platform's requests and imports `bot.py`; there is
# no CMD here for that reason. It already has a Python environment of its own in /app/.venv,
# which holds the platform's parts, so ours is laid into it rather than beside it.
FROM dailyco/pipecat-base:latest-py3.12@sha256:e11c2b2312a67d19ed23c8f4db5a57aa587666ab51a22ad1a92613d8913db128 AS cloud
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONPATH=/srv/shared \
    TZ=Asia/Kolkata
COPY packages/shared/pyproject.toml /src/packages/shared/pyproject.toml
COPY apps/voice-worker/pyproject.toml apps/voice-worker/uv.lock /src/apps/voice-worker/
RUN --mount=type=cache,target=/root/.cache/uv \
    cd /src/apps/voice-worker \
 && UV_PROJECT_ENVIRONMENT=/app/.venv \
    uv sync --locked --no-dev --inexact --no-install-package calevate-shared
COPY packages/shared/src/calevate_shared /srv/shared/calevate_shared
COPY apps/voice-worker/voice_worker voice_worker
COPY apps/voice-worker/bot.py bot.py
