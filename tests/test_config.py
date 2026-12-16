import pytest
from cryptography.fernet import Fernet

from pasterlink_bot.config import DEFAULT_API_URL, ConfigError, load_settings

TOKEN = "123456789:" + "A" * 35


def env(tmp_path, **overrides):
    base = {
        "BOT_TOKEN": TOKEN,
        "BOT_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "LOG_LEVEL": "INFO",
        "ALLOWED_TELEGRAM_USER_IDS": "111",
        "DATABASE_PATH": str(tmp_path / "bot.sqlite3"),
    }
    base.update(overrides)
    return {k: v for k, v in base.items() if v is not None}


def test_minimal_configuration_uses_the_public_api(tmp_path):
    settings = load_settings(env(tmp_path))
    assert settings.api_url == DEFAULT_API_URL == "https://pasterlink.com/api/v1"
    assert settings.log_level == "INFO"
    assert settings.allowed_user_ids == frozenset({111})


def test_api_url_trailing_slash_is_removed(tmp_path):
    assert load_settings(env(tmp_path, PASTERLINK_API_URL="https://pasterlink.com/api/v1/")).api_url == DEFAULT_API_URL


def test_allowed_user_ids_are_parsed(tmp_path):
    settings = load_settings(env(tmp_path, ALLOWED_TELEGRAM_USER_IDS=" 111, 222 ,"))
    assert settings.allowed_user_ids == frozenset({111, 222})


def test_public_mode_must_be_explicit(tmp_path):
    settings = load_settings(env(tmp_path, ALLOWED_TELEGRAM_USER_IDS=None, ALLOW_ALL_TELEGRAM_USERS="TRUE"))
    assert settings.allowed_user_ids is None


def test_allowlist_with_public_mode_off(tmp_path):
    settings = load_settings(env(tmp_path, ALLOW_ALL_TELEGRAM_USERS="false"))
    assert settings.allowed_user_ids == frozenset({111})


def test_a_minimal_environment_never_starts_an_open_bot(tmp_path):
    with pytest.raises(ConfigError) as exc:
        load_settings({"BOT_TOKEN": TOKEN, "BOT_ENCRYPTION_KEY": Fernet.generate_key().decode(),
                       "DATABASE_PATH": str(tmp_path / "bot.sqlite3")})
    assert exc.value.problems == [p for p in exc.value.problems if "ALLOWED_TELEGRAM_USER_IDS is required" in p]


def test_repr_never_contains_secrets(tmp_path):
    values = env(tmp_path)
    settings = load_settings(values)
    for name in ("BOT_TOKEN", "BOT_ENCRYPTION_KEY"):
        assert values[name] not in repr(settings)
    assert set(settings.secrets()) == {values["BOT_TOKEN"], values["BOT_ENCRYPTION_KEY"]}


@pytest.mark.parametrize(
    "overrides, fragment",
    [
        ({"BOT_TOKEN": None}, "BOT_TOKEN is required"),
        ({"BOT_TOKEN": "nope"}, "BOT_TOKEN does not look like"),
        ({"BOT_ENCRYPTION_KEY": None}, "BOT_ENCRYPTION_KEY is required"),
        ({"BOT_ENCRYPTION_KEY": "not-a-fernet-key"}, "not a valid Fernet key"),
        ({"PASTERLINK_API_URL": "http://pasterlink.com/api/v1"}, "must use https"),
        ({"PASTERLINK_API_URL": "pasterlink.com/api/v1"}, "absolute URL"),
        ({"PASTERLINK_API_URL": "https://user:pw@pasterlink.com/api/v1"}, "must not contain credentials"),
        ({"PASTERLINK_API_URL": "https://pasterlink.com/api/v1?x=1"}, "must not contain credentials"),
        ({"ALLOWED_TELEGRAM_USER_IDS": None}, "ALLOWED_TELEGRAM_USER_IDS is required"),
        ({"ALLOWED_TELEGRAM_USER_IDS": ""}, "ALLOWED_TELEGRAM_USER_IDS is required"),
        ({"ALLOWED_TELEGRAM_USER_IDS": None, "ALLOW_ALL_TELEGRAM_USERS": "false"}, "ALLOWED_TELEGRAM_USER_IDS is required"),
        ({"ALLOWED_TELEGRAM_USER_IDS": None, "ALLOW_ALL_TELEGRAM_USERS": "yes"}, "must be true or false"),
        ({"ALLOWED_TELEGRAM_USER_IDS": None, "ALLOW_ALL_TELEGRAM_USERS": "1"}, "must be true or false"),
        ({"ALLOW_ALL_TELEGRAM_USERS": "true"}, "not both"),
        ({"ALLOWED_TELEGRAM_USER_IDS": "alice"}, "ALLOWED_TELEGRAM_USER_IDS"),
        ({"ALLOWED_TELEGRAM_USER_IDS": ","}, "ALLOWED_TELEGRAM_USER_IDS"),
        ({"ALLOWED_TELEGRAM_USER_IDS": "-5"}, "ALLOWED_TELEGRAM_USER_IDS"),
        ({"LOG_LEVEL": "LOUD"}, "LOG_LEVEL"),
        ({"DATABASE_PATH": "/does/not/exist/bot.sqlite3"}, "does not exist"),
    ],
)
def test_invalid_configuration_fails_clearly(tmp_path, overrides, fragment):
    with pytest.raises(ConfigError) as exc:
        load_settings(env(tmp_path, **overrides))
    assert fragment in str(exc.value)


def test_all_problems_are_reported_without_echoing_values(tmp_path):
    bad_token = "12345:short"
    with pytest.raises(ConfigError) as exc:
        load_settings(env(tmp_path, BOT_TOKEN=bad_token, BOT_ENCRYPTION_KEY="garbage-key", LOG_LEVEL="LOUD"))
    assert len(exc.value.problems) == 3
    assert bad_token not in str(exc.value) and "garbage-key" not in str(exc.value)


def test_http_is_allowed_for_localhost_only(tmp_path):
    url = "http://127.0.0.1:8787/api/v1"
    assert load_settings(env(tmp_path, PASTERLINK_API_URL=url)).api_url == url


def test_no_internal_settings_exist(tmp_path):
    settings = load_settings(env(tmp_path))
    fields = set(settings.__dataclass_fields__)
    assert fields == {"bot_token", "encryption_key", "api_url", "log_level", "database_path", "health_file",
                      "allowed_user_ids"}
