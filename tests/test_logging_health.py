import asyncio
import io
import logging

import pytest
from cryptography.fernet import Fernet

from pasterlink_bot import health, ui
from pasterlink_bot.logging_setup import REDACTED, configure_logging, redact

from .conftest import API_KEY, CREATOR, REGULAR, add_paste, connect

BOT_TOKEN = "123456789:AAH" + "t" * 32
PASSWORD = "pw-" + "q" * 16  # built at runtime: no secret-looking literal in the repository
BODY = "this is private paste body text"
FERNET_KEY = Fernet.generate_key().decode()


class LogOutput:
    def __init__(self):
        self.stream = io.StringIO()

    def read(self) -> str:
        return self.stream.getvalue()


@pytest.fixture
def app_logging():
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    output = LogOutput()
    configure_logging("DEBUG", [BOT_TOKEN, FERNET_KEY], stream=output.stream)
    yield output
    root.handlers[:] = saved_handlers
    root.setLevel(saved_level)


def test_redact_patterns():
    test_key = "plk_test_" + "t" * 12
    bearer = "header." + "payload"
    text = (
        f"key={API_KEY} test={test_key} url=https://api.telegram.org/bot{BOT_TOKEN}/getMe "
        f"Authorization: Bearer {bearer}"
    )
    out = redact(text)
    for value in (API_KEY, test_key, BOT_TOKEN, bearer):
        assert value not in out
    assert REDACTED in out


def test_configured_secrets_are_redacted_even_in_exceptions(app_logging):
    log = logging.getLogger("pasterlink_bot.test")
    log.info("oops %s", FERNET_KEY)
    try:
        raise RuntimeError(f"failed with {BOT_TOKEN} and {API_KEY}")
    except RuntimeError:
        log.exception("boom")
    out = app_logging.read()
    assert FERNET_KEY not in out and BOT_TOKEN not in out and API_KEY not in out
    assert "boom" in out


async def test_full_flows_never_log_secrets_passwords_or_content(app_logging, user_a, user_b):
    # rejected and non-creator keys, connect, create with password, edit, delete, disconnect
    await user_b.press(ui.CONNECT)
    await user_b.send("plk_live_" + "w" * 40)
    await user_b.press(ui.CONNECT)
    await user_b.send(REGULAR)

    await connect(user_a)
    await user_a.press(ui.CREATE)
    await user_a.send(BODY)
    await user_a.press(ui.DRAFT_PASSWORD)
    await user_a.send(PASSWORD)
    await user_a.press(ui.DRAFT_CREATE)

    slug = add_paste(title="T")
    await user_a.press(ui.cb("p", "ef", slug, "pw"))
    await user_a.send(PASSWORD)
    await user_a.press(ui.cb("p", "ef", slug, "body"))
    await user_a.send(BODY)
    await user_a.press(ui.cb("p", "d", slug))
    await user_a.press(user_a.button("🗑 Yes"))
    await user_a.press(ui.cb("p", "v", "missing1"))
    await user_a.press(ui.DISCONNECT)

    out = app_logging.read()
    for event in ("account_connected", "paste_created", "paste_updated", "paste_deleted", "account_disconnected",
                  "connect_rejected", "reason=unauthorized", "reason=not_creator", "status=404"):
        assert event in out, event
    for secret in (CREATOR, REGULAR, "plk_live_", PASSWORD, BODY, "creator@example.com", BOT_TOKEN):
        assert secret not in out, f"leaked: {secret[:12]}…"


def test_heartbeat_file_freshness(tmp_path):
    path = str(tmp_path / "health")
    assert not health.is_healthy(path)
    health.write_heartbeat(path, now=1000)
    assert health.is_healthy(path, max_age=150, now=1100)
    assert not health.is_healthy(path, max_age=150, now=1200)
    health.clear_heartbeat(path)
    assert not health.is_healthy(path)


def test_garbage_heartbeat_is_unhealthy(tmp_path):
    path = tmp_path / "health"
    path.write_text("not-a-number")
    assert not health.is_healthy(str(path))


async def test_heartbeat_loop_writes_only_while_polling_and_telegram_answers(tmp_path):
    path = str(tmp_path / "health")
    state = {"polling": False, "fail": False}

    async def probe():
        if state["fail"]:
            raise TimeoutError()

    task = asyncio.create_task(health.heartbeat_loop(path, lambda: state["polling"], probe, interval=0.01))
    await asyncio.sleep(0.05)
    assert not health.is_healthy(path)

    state["polling"] = True
    await asyncio.sleep(0.05)
    assert health.is_healthy(path)

    health.clear_heartbeat(path)
    state["fail"] = True
    await asyncio.sleep(0.05)
    assert not health.is_healthy(path)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_healthcheck_entrypoint_exit_codes(tmp_path, monkeypatch):
    path = str(tmp_path / "health")
    monkeypatch.setenv("HEALTH_FILE", path)
    assert health.main() == 1
    health.write_heartbeat(path)
    assert health.main() == 0
