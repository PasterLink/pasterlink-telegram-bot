"""File-based liveness for Docker HEALTHCHECK: no HTTP server needed for a long-polling bot.

The heartbeat is written only while the polling loop is running AND Telegram answers
getMe, so a crashed updater, a blocked event loop or lost connectivity all go stale.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from collections.abc import Awaitable, Callable

log = logging.getLogger(__name__)

HEARTBEAT_INTERVAL_SECONDS = 30
MAX_AGE_SECONDS = 150


def write_heartbeat(path: str, now: float | None = None) -> None:
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(str(int(now if now is not None else time.time())))
    os.replace(tmp, path)


def clear_heartbeat(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def is_healthy(path: str, max_age: int = MAX_AGE_SECONDS, now: float | None = None) -> bool:
    try:
        with open(path, encoding="utf-8") as fh:
            last = int(fh.read().strip())
    except (OSError, ValueError):
        return False
    return 0 <= (now if now is not None else time.time()) - last <= max_age


async def heartbeat_loop(
    path: str,
    is_polling: Callable[[], bool],
    probe: Callable[[], Awaitable[object]],
    interval: float = HEARTBEAT_INTERVAL_SECONDS,
) -> None:
    while True:
        try:
            if is_polling():
                await asyncio.wait_for(probe(), timeout=20)
                write_heartbeat(path)
            else:
                log.warning("heartbeat_skipped reason=not_polling")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - any failure just means "not healthy this round"
            log.warning("heartbeat_failed error=%s", type(exc).__name__)
        await asyncio.sleep(interval)


def main() -> int:
    path = os.environ.get("HEALTH_FILE") or "/tmp/pasterlink-bot.health"
    return 0 if is_healthy(path) else 1


if __name__ == "__main__":
    sys.exit(main())
