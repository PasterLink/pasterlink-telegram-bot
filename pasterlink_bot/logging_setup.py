"""Logging that cannot leak credentials, even if a secret reaches a log call by mistake."""

from __future__ import annotations

import logging
import re
import sys
from typing import TextIO

REDACTED = "[REDACTED]"

# Patterns catch API keys and Telegram tokens anywhere. The encryption key looks like any
# other base64 string, so it is redacted by value instead (see Settings.secrets()).
_PATTERNS = [
    re.compile(r"plk_(?:live|test)_[A-Za-z0-9]+"),
    re.compile(r"(?i)(bearer\s+)\S+"),
    re.compile(r"bot\d{5,}:[A-Za-z0-9_-]+"),
    re.compile(r"\b\d{5,}:[A-Za-z0-9_-]{30,}\b"),
]


class RedactingFormatter(logging.Formatter):
    def __init__(self, fmt: str, secrets: list[str] | None = None):
        super().__init__(fmt)
        self._secrets = sorted({s for s in (secrets or []) if s and len(s) >= 8}, key=len, reverse=True)

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record), self._secrets)


def redact(text: str, secrets: list[str] | None = None) -> str:
    for secret in secrets or []:
        text = text.replace(secret, REDACTED)
    for pattern in _PATTERNS:
        text = pattern.sub(lambda m: (m.group(1) if m.groups() else "") + REDACTED, text)
    return text


def configure_logging(level: str, secrets: list[str], stream: TextIO | None = None) -> None:
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(name)s %(message)s", secrets))

    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)

    # httpx logs every request URL at INFO, and Telegram URLs embed the bot token.
    for noisy in ("httpx", "httpcore", "telegram.ext.Updater", "apscheduler", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
