# syntax=docker/dockerfile:1
# The call loop's two images, built from the repository root:
#
#   docker build -f apps/voice-worker/Dockerfile --target server -t whyb/voice-worker .
#       our own server (`compose.voice.yml`): many calls in one process
#   docker build -f apps/voice-worker/Dockerfile -t whyb/voice-worker-cloud .
#       Pipecat Cloud: one call in one process, on their base image
#
# `cloud` is last because Pipecat Cloud builds the last stage and takes no `--target`
# (`pcc-deploy.toml`). Every base below is a multi-architecture index pinned by digest: our
# servers are amd64 and Pipecat Cloud's Mumbai region is arm64. The `syntax` line is first
# because BuildKit reads a parser directive only before any comment.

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
    uv sync --locked --no-dev --no-install-package whyb-shared

# --- our own server ------------------------------------------------------------------------------
FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df AS server
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 10001 whyb
COPY --from=builder /opt/venv /opt/venv
WORKDIR /srv/voice-worker
COPY packages/shared/src/whyb_shared /srv/shared/whyb_shared
COPY apps/voice-worker/voice_worker voice_worker
COPY apps/voice-worker/serve.py serve.py
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/srv/shared \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Kolkata
USER whyb
EXPOSE 8080
# Python itself and not a shell, so SIGTERM reaches the process that drains on it.
CMD ["python", "serve.py"]

# --- Pipecat Cloud -------------------------------------------------------------------------------
# Their image holds the program that takes the platform's requests and imports `bot.py` from its
# working directory; there is no CMD here for that reason. The tag is a release, as their docs
# recommend for production (`own-loop-findings/2026-12-11/pipecat-docs/pipecat-cloud/
# fundamentals/agent-images.md:233-238`), and the digest is that tag's multi-architecture index
# (linux/amd64 and linux/arm64), read from Docker Hub on 11 Dec 2026. That release's image config
# sets WORKDIR /app and runs `python app.py` from /app/.venv, which it first fills with its own
# `uv sync`.
FROM dailyco/pipecat-base:0.4.5-py3.12@sha256:e11c2b2312a67d19ed23c8f4db5a57aa587666ab51a22ad1a92613d8913db128 AS cloud
# What the deployment publishes to Pipecat Cloud: without PCC_WITHHOLD_CONTENT it sends them
# transcripts, error messages and tool arguments and results; PIPECAT_LOG_LEVEL is DEBUG unless
# set (`agent-images.md:148,152,161-162`). Hard rule 6 keeps both off their store. Withholding
# does not change the logs, which `voice_worker/logs.py` keeps to ids.
ENV PCC_WITHHOLD_CONTENT=true \
    PIPECAT_LOG_LEVEL=INFO \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONPATH=/srv/shared \
    TZ=Asia/Kolkata
WORKDIR /app
# Our dependencies go into the environment the base runs, /app/.venv, as their own Dockerfile
# does (`agent-images.md:25-45`, `uv sync` in /app). The manifests are bind-mounted rather than
# copied, so nothing of ours is written into /app beyond that environment and the two files
# below, which they place there too (`:44`, `:121-122`). `--inexact` keeps the packages the base
# installed for its own program, which an exact sync of our lock would remove; `uv pip check`
# then fails the build if our lock broke one of their requirements.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=packages/shared/pyproject.toml,target=/src/packages/shared/pyproject.toml \
    --mount=type=bind,source=apps/voice-worker/pyproject.toml,target=/src/apps/voice-worker/pyproject.toml \
    --mount=type=bind,source=apps/voice-worker/uv.lock,target=/src/apps/voice-worker/uv.lock \
    cd /src/apps/voice-worker \
 && UV_PROJECT_ENVIRONMENT=/app/.venv \
    uv sync --locked --no-dev --inexact --no-install-package whyb-shared \
 && uv pip check --python /app/.venv/bin/python
COPY packages/shared/src/whyb_shared /srv/shared/whyb_shared
COPY apps/voice-worker/voice_worker voice_worker
COPY apps/voice-worker/bot.py bot.py
# Our own files compiled too, as `UV_COMPILE_BYTECODE` does the packages: a copy is a new container
# each time, so uncompiled they are compiled again while a caller waits (0.3 s of processor time,
# which is 0.6 s on the half processor a copy has).
RUN /app/.venv/bin/python -m compileall -q bot.py voice_worker /srv/shared
