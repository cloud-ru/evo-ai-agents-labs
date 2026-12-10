# Python 3.12 — совпадает с requires-python в pyproject.toml
FROM python:3.12-slim-bookworm

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_HTTP_TIMEOUT=300 \
    UV_HTTP_RETRIES=5

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir --default-timeout=300 --retries=5 uv \
    && useradd --create-home --shell /bin/bash --uid 10001 mcp

# Метаданные и lock — слой кешируется при неизменных зависимостях
COPY pyproject.toml uv.lock README.md ./

RUN uv sync --frozen --no-dev --no-install-project \
    && uv cache clean

COPY --chown=10001:10001 src/ ./src/

USER 10001

EXPOSE 8000

ENV HOME=/tmp \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app/src \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONHASHSEED=random

CMD ["python", "src/server.py"]
