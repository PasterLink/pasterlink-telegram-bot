from cryptography.fernet import Fernet
from telegram.ext import CallbackQueryHandler, CommandHandler, MessageHandler

from pasterlink_bot import app
from pasterlink_bot.api import Api
from pasterlink_bot.config import load_settings
from pasterlink_bot.crypto import SecretBox
from pasterlink_bot.storage import Storage

from .conftest import API_KEY

TOKEN = "123456789:" + "A" * 35


def env(tmp_path, key):
    return {
        "BOT_TOKEN": TOKEN,
        "PASTERLINK_API_URL": "http://127.0.0.1:9/api/v1",
        "BOT_ENCRYPTION_KEY": key,
        "ALLOWED_TELEGRAM_USER_IDS": "555000111",
        "DATABASE_PATH": str(tmp_path / "bot.sqlite3"),
        "HEALTH_FILE": str(tmp_path / "health"),
    }


async def test_application_builds_offline_with_all_handlers(tmp_path):
    key = Fernet.generate_key().decode()
    settings = load_settings(env(tmp_path, key))
    storage = Storage(settings.database_path, SecretBox(key))
    api = Api(settings.api_url)
    try:
        application = app.build_application(settings, storage, api)
        kinds = {type(h) for group in application.handlers.values() for h in group}
        assert {CommandHandler, CallbackQueryHandler, MessageHandler} <= kinds
        assert application.bot_data["service"].storage is storage
        assert application.bot_data["service"].allowed_user_ids == frozenset({555000111})
    finally:
        storage.close()


def test_main_exits_with_config_error_code(monkeypatch, capsys):
    assert app.main() == app.EXIT_CONFIG
    assert "BOT_TOKEN is required" in capsys.readouterr().err


def test_main_refuses_to_start_with_a_different_encryption_key(tmp_path, monkeypatch):
    original = Fernet.generate_key().decode()
    Storage(str(tmp_path / "bot.sqlite3"), SecretBox(original)).close()

    for name, value in env(tmp_path, Fernet.generate_key().decode()).items():
        monkeypatch.setenv(name, value)
    assert app.main() == app.EXIT_ENCRYPTION_KEY


def _run_main_with_failing_polling(tmp_path, monkeypatch, capsys, exc, **overrides):
    import logging

    for name, value in (env(tmp_path, Fernet.generate_key().decode()) | overrides).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr("telegram.ext.Application.run_polling", lambda self, **kw: (_ for _ in ()).throw(exc))

    root = logging.getLogger()
    saved = root.handlers[:], root.level
    try:
        code = app.main()
    finally:
        root.handlers[:] = saved[0]
        root.setLevel(saved[1])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_rejected_bot_token_exits_without_printing_the_token(tmp_path, monkeypatch, capsys):
    from telegram.error import InvalidToken

    code, output = _run_main_with_failing_polling(
        tmp_path, monkeypatch, capsys, InvalidToken(f"The token `{TOKEN}` was rejected by the server.")
    )
    assert code == app.EXIT_INVALID_BOT_TOKEN
    assert "telegram_rejected_bot_token" in output
    assert TOKEN not in output and TOKEN.split(":")[1] not in output


def test_crash_is_logged_redacted(tmp_path, monkeypatch, capsys):
    code, output = _run_main_with_failing_polling(
        tmp_path, monkeypatch, capsys, RuntimeError(f"boom {TOKEN} {API_KEY}")
    )
    assert code == app.EXIT_FAILURE
    assert "bot_crashed" in output
    assert TOKEN.split(":")[1] not in output and API_KEY not in output


def test_public_mode_is_logged_as_a_warning(tmp_path, monkeypatch, capsys):
    code, output = _run_main_with_failing_polling(
        tmp_path, monkeypatch, capsys, RuntimeError("stop"), ALLOWED_TELEGRAM_USER_IDS="", ALLOW_ALL_TELEGRAM_USERS="true"
    )
    assert "access_public" in output


def test_allowlist_is_logged_without_listing_ids(tmp_path, monkeypatch, capsys):
    code, output = _run_main_with_failing_polling(tmp_path, monkeypatch, capsys, RuntimeError("stop"))
    assert "access_restricted users=1" in output and "555000111" not in output


def test_main_refuses_to_start_without_an_access_decision(tmp_path, monkeypatch, capsys):
    for name, value in env(tmp_path, Fernet.generate_key().decode()).items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("ALLOWED_TELEGRAM_USER_IDS")
    assert app.main() == app.EXIT_CONFIG
    assert "ALLOW_ALL_TELEGRAM_USERS=true" in capsys.readouterr().err
