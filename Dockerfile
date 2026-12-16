# Pinned by digest for reproducible builds; Dependabot proposes updates.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

LABEL org.opencontainers.image.title="pasterlink-telegram-bot" \
      org.opencontainers.image.description="Self-hosted Telegram bot for the PasterLink Creator API" \
      org.opencontainers.image.source="https://github.com/PasterLink/pasterlink-telegram-bot" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATABASE_PATH=/data/bot.sqlite3 \
    HEALTH_FILE=/tmp/pasterlink-bot.health

WORKDIR /app

RUN groupadd --system --gid 10001 bot \
    && useradd --system --uid 10001 --gid bot --home-dir /app --shell /usr/sbin/nologin bot \
    && mkdir -p /data \
    && chown bot:bot /data

COPY requirements.txt .
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.txt

COPY LICENSE ./LICENSE
COPY pasterlink_bot ./pasterlink_bot
COPY --chmod=755 docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

# The entrypoint starts as root only to chown the mounted /data volume, then
# drops to the non-root "bot" user (uid 10001) before running Python.

VOLUME ["/data"]

# Heartbeat is refreshed every 30s while polling works and Telegram answers getMe.
HEALTHCHECK --interval=60s --timeout=10s --start-period=90s --retries=3 \
    CMD ["python", "-m", "pasterlink_bot.health"]

STOPSIGNAL SIGTERM

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
# Exec form: python is PID 1 and receives SIGTERM directly for a graceful stop.
CMD ["python", "-m", "pasterlink_bot"]
