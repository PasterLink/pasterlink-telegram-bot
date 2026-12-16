#!/bin/sh
# Docker volumes are often mounted root-owned. Fix ownership of the data
# directory as root, then drop to the unprivileged "bot" user. exec keeps the
# bot as PID 1 so SIGTERM reaches it directly.
set -eu

DATA_DIR="$(dirname "${DATABASE_PATH:-/data/bot.sqlite3}")"

if [ "$(id -u)" = "0" ]; then
    mkdir -p "$DATA_DIR"
    chown -R bot:bot "$DATA_DIR"
    chmod 700 "$DATA_DIR"
    exec setpriv --reuid=bot --regid=bot --init-groups -- "$@"
fi

exec "$@"
