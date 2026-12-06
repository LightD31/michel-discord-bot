# syntax=docker/dockerfile:1.7

# Every base is pinned by digest so builds are reproducible; Dependabot (docker
# ecosystem) bumps the tag and the digest together. Keep the uv version in step
# with UV_TOOL_VERSION in .github/workflows/ci.yml.
FROM ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af AS uv

FROM python:3.15-slim@sha256:65a65fc7b30b06cb6df4930fd4650697cb23f4c2698ab81fc87e4b031bc36928 AS builder

# Bytecode is compiled at install time (as pip did) for a faster first start;
# copy mode because the uv cache mount sits on another filesystem; the image's
# own interpreter is used, never a downloaded one.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /app

COPY --from=uv /uv /usr/local/bin/uv

# Install from the committed lockfile (uv.lock, see CLAUDE.md) so image builds
# are reproducible; --locked fails the build if it lags behind pyproject.toml.
# Copy only the two files uv needs first, so the dep-install layer stays cached
# as long as the pins don't change. Dev tools are left out.
COPY pyproject.toml uv.lock /app/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev

# ─── runtime ───────────────────────────────────────────────────────────
FROM python:3.15-slim@sha256:65a65fc7b30b06cb6df4930fd4650697cb23f4c2698ab81fc87e4b031bc36928 AS runtime

LABEL org.opencontainers.image.source="https://github.com/LightD31/michel-discord-bot" \
      org.opencontainers.image.description="Michel — modular multi-guild Discord bot (interactions.py + MongoDB + optional FastAPI dashboard)." \
      org.opencontainers.image.licenses="GPL-3.0-or-later"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PATH="/opt/venv/bin:$PATH"

# The dashboard and /metrics listen on every interface of the container unless
# config.json names a host (run by hand, they default to 127.0.0.1); the port
# mapping in docker-compose.yml decides what is reachable.
ENV MICHEL_BIND_HOST=0.0.0.0

RUN useradd --system --create-home --uid 1000 michel

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
# The code belongs to root and is read-only for the bot: a compromised process
# can't rewrite what runs at the next restart. What the bot writes lives in the
# data/ and config/ volumes (created here, owned by the bot, for a run without
# them). Bytecode is compiled now, since the bot can't write it later.
COPY ./ /app/
RUN python -m compileall -q -j 0 /app/main.py /app/src /app/features /app/extensions /app/scripts \
    && mkdir -p /app/data /app/config \
    && chown michel:michel /app/data /app/config

USER michel

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import os, time; s=os.stat('/tmp/bot_heartbeat'); exit(0 if time.time()-s.st_mtime < 60 else 1)"

CMD ["python", "main.py"]
