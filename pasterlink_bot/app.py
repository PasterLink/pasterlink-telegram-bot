"""Process entry point: validate config, open storage, run long polling until SIGTERM/SIGINT."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys

from telegram import Update
from telegram.error import InvalidToken
from telegram.ext import Application, ApplicationBuilder

from . import __version__
from .api import Api
from .config import ConfigError, Settings, load_settings
from .crypto import SecretBox
from .handlers import register
from .health import clear_heartbeat, heartbeat_loop
from .logging_setup import configure_logging
from .service import BotService
from .storage import EncryptionKeyMismatch, Storage

log = logging.getLogger("pasterlink_bot")

EXIT_FAILURE = 1
EXIT_CONFIG = 2
EXIT_ENCRYPTION_KEY = 3
EXIT_INVALID_BOT_TOKEN = 4


def _log_uncaught(exc_type, exc, tb) -> None:
    # Python prints uncaught tracebacks straight to stderr, bypassing the redacting
    # formatter, and some library errors embed the bot token in their message.
    log.critical("uncaught_exception error=%s", exc_type.__name__, exc_info=(exc_type, exc, tb))


def build_application(settings: Settings, storage: Storage, api: Api) -> Application:
    heartbeat: dict[str, asyncio.Task[None]] = {}

    async def post_init(app: Application) -> None:
        heartbeat["task"] = asyncio.create_task(
            heartbeat_loop(
                settings.health_file,
                is_polling=lambda: bool(app.updater and app.updater.running),
                probe=app.bot.get_me,
            )
        )
        log.info("bot_started version=%s username=%s", __version__, app.bot.username)

    async def post_shutdown(app: Application) -> None:
        task = heartbeat.get("task")
        if task:
            task.cancel()
        clear_heartbeat(settings.health_file)
        storage.close()
        log.info("bot_stopped")

    application = (
        ApplicationBuilder()
        .token(settings.bot_token)
        .concurrent_updates(16)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    register(application, BotService(storage, api, allowed_user_ids=settings.allowed_user_ids))
    return application


def main() -> int:
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_CONFIG

    configure_logging(settings.log_level, settings.secrets())
    sys.excepthook = _log_uncaught

    try:
        storage = Storage(settings.database_path, SecretBox(settings.encryption_key))
    except EncryptionKeyMismatch as exc:
        log.critical("startup_failed reason=encryption_key_mismatch detail=%s", exc)
        return EXIT_ENCRYPTION_KEY

    log.info("storage_ready path=%s schema_version=%s", settings.database_path, storage.schema_version())
    if settings.allowed_user_ids is None:
        log.warning("access_public reason=ALLOW_ALL_TELEGRAM_USERS_true")
    else:
        log.info("access_restricted users=%s", len(settings.allowed_user_ids))
    api = Api(settings.api_url)
    application = build_application(settings, storage, api)

    # run_polling stops gracefully on SIGTERM (docker stop) and SIGINT.
    try:
        application.run_polling(
            allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY],
            stop_signals=(signal.SIGINT, signal.SIGTERM),
        )
    except InvalidToken:
        # The exception text contains the token itself, so it is deliberately not logged.
        log.critical("startup_failed reason=telegram_rejected_bot_token")
        return EXIT_INVALID_BOT_TOKEN
    except Exception:
        log.exception("bot_crashed")
        return EXIT_FAILURE
    return 0
