# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:0.11.19 AS uv

FROM python:3.12-slim-bookworm AS base
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

FROM base AS prod
ARG APP_UID=1000
ARG APP_GID=1000
COPY yttriage ./yttriage
COPY README.md config.example.toml ./
RUN uv sync --frozen --no-dev \
    && groupadd -g ${APP_GID} app \
    && useradd -u ${APP_UID} -g ${APP_GID} -m -s /usr/sbin/nologin app \
    && mkdir -p /app/data && chown -R app:app /app/data
USER app
ENV YTTRIAGE_HOST=0.0.0.0 \
    YTTRIAGE_PORT=8792 \
    YTTRIAGE_CONFIG=/app/config.toml
EXPOSE 8792
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8792/api/state', timeout=4)"
CMD ["yttriage", "run"]
