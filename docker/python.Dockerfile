# API and worker images. CPU-only: no CUDA, engines, model weights or credentials.
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

FROM base AS builder
COPY --from=ghcr.io/astral-sh/uv:0.9.9@sha256:f6e3549ed287fee0ddde2460a2a74a2d74366f84b04aaa34c1f19fec40da8652 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1
# Third-party dependencies first: source edits do not invalidate this layer.
COPY pyproject.toml uv.lock ./
COPY apps/api/pyproject.toml apps/api/pyproject.toml
COPY packages/inferlab_core/pyproject.toml packages/inferlab_core/pyproject.toml
COPY worker/pyproject.toml worker/pyproject.toml
RUN uv sync --locked --no-dev --no-cache --no-install-workspace --package inferlab-api
COPY apps/api/src apps/api/src
COPY packages/inferlab_core/src packages/inferlab_core/src

FROM builder AS api-builder
RUN uv sync --locked --no-dev --no-cache --no-editable --package inferlab-api

FROM builder AS worker-builder
COPY worker/src worker/src
RUN uv sync --locked --no-dev --no-cache --no-editable --package inferlab-worker

FROM base AS runtime
RUN groupadd --gid 10001 inferlab \
  && useradd --uid 10001 --gid inferlab --no-create-home --home-dir /nonexistent inferlab \
  && install -d -o inferlab -g inferlab /var/lib/inferlab
ENV PATH=/app/.venv/bin:$PATH
COPY --chmod=0755 docker/entrypoint.sh /usr/local/bin/inferlab-entrypoint
ENTRYPOINT ["inferlab-entrypoint"]

FROM runtime AS api
COPY --from=api-builder /app/.venv .venv
COPY alembic.ini ./
COPY migrations migrations
COPY docker/provision.py docker/provision.py
USER inferlab
EXPOSE 8000
# 0.0.0.0 is the container's own interface; Compose publishes it on 127.0.0.1 only.
CMD ["uvicorn", "inferlab_api.main:app", "--host", "0.0.0.0", "--port", "8000", \
  "--ssl-certfile", "/run/secrets/tls-cert", "--ssl-keyfile", "/run/secrets/tls-key", \
  "--no-access-log", "--no-proxy-headers", "--timeout-graceful-shutdown", "10"]

FROM runtime AS worker
COPY --from=worker-builder /app/.venv .venv
USER inferlab
CMD ["inferlab-worker"]
