# syntax=docker/dockerfile:1
# Multi-stage сборка: зависимости ставятся в builder, в runtime едет только venv.
# Контекст сборки — корень проекта concierge_bot/ (см. docker-compose.yml: context: .).

FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build
COPY requirements.txt requirements-chroma.txt ./
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install -r requirements-chroma.txt


FROM python:3.12-slim AS runtime

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    CHROMA_PATH=/app/data/chroma \
    UPLOAD_DIR=/app/data/uploads

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app

COPY concierge_bot ./concierge_bot
COPY alembic ./alembic
COPY alembic.ini ./alembic.ini

RUN useradd --create-home --uid 10001 bot \
    && mkdir -p /app/data \
    && chown -R bot:bot /app

USER bot

HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8080/healthz')"]

CMD ["python", "-m", "concierge_bot.main", "run"]
