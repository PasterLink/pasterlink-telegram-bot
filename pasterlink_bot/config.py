"""Startup configuration. Every problem is reported at once, and no secret value is ever echoed."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlparse

from cryptography.fernet import Fernet

DEFAULT_API_URL = "https://pasterlink.com/api/v1"

_TELEGRAM_TOKEN_PATTERN = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{30,}$")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


class ConfigError(Exception):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("Invalid configuration:\n" + "\n".join(f"  - {p}" for p in problems))


@dataclass(frozen=True)
class Settings:
    bot_token: str = field(repr=False)
    encryption_key: str = field(repr=False)
    api_url: str = DEFAULT_API_URL
    log_level: str = "INFO"
    database_path: str = "/data/bot.sqlite3"
    health_file: str = "/tmp/pasterlink-bot.health"
    allowed_user_ids: frozenset[int] | None = None
    """Telegram user ids allowed to use the bot. None only in public mode (ALLOW_ALL_TELEGRAM_USERS=true)."""

    def secrets(self) -> list[str]:
        return [self.bot_token, self.encryption_key]


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env
    problems: list[str] = []

    def get(name: str) -> str:
        return (env.get(name) or "").strip()

    bot_token = get("BOT_TOKEN")
    if not bot_token:
        problems.append("BOT_TOKEN is required (create a bot with @BotFather).")
    elif not _TELEGRAM_TOKEN_PATTERN.match(bot_token):
        problems.append("BOT_TOKEN does not look like a Telegram bot token (expected <digits>:<token>).")

    api_url = get("PASTERLINK_API_URL").rstrip("/") or DEFAULT_API_URL
    parsed = urlparse(api_url)
    if not parsed.netloc or parsed.scheme not in {"https", "http"}:
        problems.append("PASTERLINK_API_URL must be an absolute URL such as https://pasterlink.com/api/v1.")
    elif parsed.scheme == "http" and parsed.hostname not in _LOCAL_HOSTS:
        problems.append("PASTERLINK_API_URL must use https:// (plain http is only allowed for localhost).")
    elif parsed.username or parsed.password or parsed.query or parsed.fragment:
        problems.append("PASTERLINK_API_URL must not contain credentials, a query or a fragment.")

    encryption_key = get("BOT_ENCRYPTION_KEY")
    if not encryption_key:
        problems.append(
            "BOT_ENCRYPTION_KEY is required. Generate one with: "
            "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
        )
    else:
        try:
            Fernet(encryption_key.encode())
        except (ValueError, TypeError):
            problems.append("BOT_ENCRYPTION_KEY is not a valid Fernet key (32 url-safe base64-encoded bytes).")

    log_level = (get("LOG_LEVEL") or "INFO").upper()
    if log_level not in _LOG_LEVELS:
        problems.append(f"LOG_LEVEL must be one of {', '.join(sorted(_LOG_LEVELS))}.")

    # Secure by default: the bot refuses to start unless access is restricted to a list of
    # users, or public access is switched on explicitly. It is never open by accident.
    allowed: frozenset[int] | None = None
    raw_allowed = get("ALLOWED_TELEGRAM_USER_IDS")
    public = get("ALLOW_ALL_TELEGRAM_USERS").lower()
    if public not in {"", "true", "false"}:
        problems.append("ALLOW_ALL_TELEGRAM_USERS must be true or false.")
    elif public == "true" and raw_allowed:
        problems.append("Set either ALLOWED_TELEGRAM_USER_IDS or ALLOW_ALL_TELEGRAM_USERS=true, not both.")
    elif public != "true" and not raw_allowed:
        problems.append(
            "ALLOWED_TELEGRAM_USER_IDS is required: a comma-separated list of the Telegram user ids allowed "
            "to use the bot. To let anyone use it instead, set ALLOW_ALL_TELEGRAM_USERS=true."
        )
    elif raw_allowed:
        ids = [part.strip() for part in raw_allowed.split(",") if part.strip()]
        if not ids or not all(part.isdigit() for part in ids):
            problems.append("ALLOWED_TELEGRAM_USER_IDS must be a comma-separated list of numeric Telegram user ids.")
        else:
            allowed = frozenset(int(part) for part in ids)

    database_path = get("DATABASE_PATH") or "/data/bot.sqlite3"
    database_dir = os.path.dirname(os.path.abspath(database_path))
    if not os.path.isdir(database_dir):
        problems.append(f"The directory for DATABASE_PATH does not exist: {database_dir}")
    elif not os.access(database_dir, os.W_OK):
        problems.append(f"The directory for DATABASE_PATH is not writable: {database_dir}")

    health_file = get("HEALTH_FILE") or "/tmp/pasterlink-bot.health"

    if problems:
        raise ConfigError(problems)

    return Settings(
        bot_token=bot_token,
        encryption_key=encryption_key,
        api_url=api_url,
        log_level=log_level,
        database_path=database_path,
        health_file=health_file,
        allowed_user_ids=allowed,
    )
