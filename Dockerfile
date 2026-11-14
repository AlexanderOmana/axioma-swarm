# syntax=docker/dockerfile:1
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    APP_HOME=/app

WORKDIR ${APP_HOME}

# Dependencias del sistema minimas. sqlite3 viene incluido en Python.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Usuario sin privilegios.
RUN groupadd --system --gid 10001 axioma \
    && useradd --system --uid 10001 --gid axioma --create-home --shell /usr/sbin/nologin axioma

COPY requirements.txt ./
RUN python -m pip install --upgrade pip \
    && python -m pip install -r requirements.txt

COPY --chown=axioma:axioma . .

RUN mkdir -p /app/data /app/logs \
    && chown -R axioma:axioma /app/data /app/logs

USER axioma

# El healthcheck comprueba que SQLite responde y el esquema existe.
HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
    CMD ["python", "-m", "scripts.healthcheck"]

# Por defecto opera como bot de Telegram 24/7.
# Sin TELEGRAM_BOT_TOKEN y OWNER_TELEGRAM_ID fallara de forma explicita.
CMD ["python", "-m", "agents.nexus_core", "--telegram"]
