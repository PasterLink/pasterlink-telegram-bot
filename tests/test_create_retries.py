"""Paste creation is never repeated automatically after an ambiguous failure.

A timeout, a dropped connection or a 5xx can happen after PasterLink created the
paste. Repeating the request could then create a duplicate, so the bot sends it
once, keeps the draft, and lets the user press Create again. That retry reuses
the draft's idempotency key, so PasterLink returns the original paste if it
exists. Only a 429 (rejected before processing) is retried automatically.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from pasterlink_bot import api as api_module
from pasterlink_bot import ui
from pasterlink_bot.service import BotService

from .conftest import USER_A, RecordingApi, TelegramUser

KEY = "plk_live_" + "c" * 40


class FlakyApi(BaseHTTPRequestHandler):
    mode = "503"
    requests: list[dict[str, str | None]] = []

    def log_message(self, *args: object) -> None:
        pass

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        FlakyApi.requests.append({"path": self.path, "idempotency_key": self.headers.get("Idempotency-Key")})
        mode = FlakyApi.mode
        if mode == "hang":
            time.sleep(1.0)  # longer than the client's timeout
            return self._json(201, _paste())
        if mode == "drop":
            self.close_connection = True
            self.connection.shutdown(2)  # hang up without any response
            return
        if mode == "429":
            if len(FlakyApi.requests) == 1:
                return self._json(429, {"message": "Too Many Attempts."}, {"Retry-After": "1"})
            return self._json(201, _paste())
        return self._json(int(mode), {"error": {"code": "SERVER_ERROR", "message": "Server error."}})

    def _json(self, status: int, body: object, headers: dict[str, str] | None = None) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)


def _paste() -> dict[str, object]:
    return {"id": 1, "slug": "fresh001", "url": "https://pasterlink.com/paste/fresh001", "title": None,
            "body": "<p>x</p>", "as_button": False, "status": "active", "seen_nbr": 0,
            "password_protected": False, "created_at": None, "updated_at": None}


@pytest.fixture
def flaky_url() -> Iterator[str]:
    FlakyApi.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), FlakyApi)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host, port = server.server_address[:2]
    yield f"http://{host}:{port}/api/v1"
    server.shutdown()
    server.server_close()


@pytest.fixture
def user(storage, flaky_url, sleeps, monkeypatch) -> TelegramUser:
    monkeypatch.setattr(api_module, "REQUEST_TIMEOUT_SECONDS", 0.3)
    storage.save_connection(USER_A, KEY, 1, "Test Creator", True)
    svc = BotService(storage, RecordingApi(flaky_url, sleeps), allowed_user_ids=frozenset({USER_A}))
    return TelegramUser(USER_A, {"service": svc})


async def press_create(user: TelegramUser) -> None:
    await user.press(ui.CREATE)
    await user.send("content")
    await user.press(ui.DRAFT_CREATE)


@pytest.mark.parametrize(
    "mode, message",
    [
        ("500", "having trouble"),
        ("502", "having trouble"),
        ("503", "having trouble"),
        ("504", "having trouble"),
        ("hang", "did not answer in time"),
        ("drop", "could not be reached"),
    ],
)
async def test_ambiguous_failures_are_sent_once_and_never_retried(user, sleeps, mode, message):
    FlakyApi.mode = mode
    await press_create(user)

    assert len(FlakyApi.requests) == 1, FlakyApi.requests
    assert sleeps == []
    assert message in user.last_text and "Draft ready" in user.last_text

    # The user decides to try again: one more request, with the same idempotency key.
    await user.press(ui.DRAFT_CREATE)
    keys = [r["idempotency_key"] for r in FlakyApi.requests]
    assert len(keys) == 2 and keys[0] == keys[1] and keys[0]


async def test_a_new_draft_gets_a_new_idempotency_key(user):
    FlakyApi.mode = "503"
    await press_create(user)
    await user.press(ui.CANCEL)
    await press_create(user)
    keys = [r["idempotency_key"] for r in FlakyApi.requests]
    assert len(keys) == 2 and keys[0] != keys[1]


async def test_rate_limit_is_the_only_automatic_retry(user, sleeps):
    FlakyApi.mode = "429"
    await press_create(user)
    assert len(FlakyApi.requests) == 2 and sleeps == [1.0]
    assert FlakyApi.requests[0]["idempotency_key"] == FlakyApi.requests[1]["idempotency_key"]
    assert "Paste created!" in user.last_text


def test_client_allows_at_most_one_retry():
    client = api_module.Api("https://pasterlink.com/api/v1")._default_client(KEY)
    assert client.max_retries == 1


async def test_failure_message_explains_the_window_without_promising_safety(user):
    FlakyApi.mode = "503"
    await press_create(user)
    text = user.last_text
    assert "within a minute" in text and "can't rule it out" in text and "My Pastes" in text
    for promise in ("safe", "guarantee", "no duplicate", "never"):
        assert promise not in text.lower(), promise


async def test_non_ambiguous_failures_do_not_mention_the_window(storage, mock_url, reset, sleeps):
    # A 422 means nothing was created: there is nothing to deduplicate.
    storage.save_connection(USER_A, "test-creator-key", 1, "Test Creator", True)
    svc = BotService(storage, RecordingApi(mock_url, sleeps), allowed_user_ids=frozenset({USER_A}))
    u = TelegramUser(USER_A, {"service": svc})
    await u.press(ui.CREATE)
    await u.send("content")
    u.user_data["draft"].parts = ["   "]
    await u.press(ui.DRAFT_CREATE)
    assert "did not accept" in u.last_text and "60 seconds" not in u.last_text


async def test_retry_after_the_window_warns_once_before_sending(user, monkeypatch):
    from pasterlink_bot import handlers

    now = [1000.0]
    monkeypatch.setattr(handlers, "_clock", lambda: now[0])
    FlakyApi.mode = "503"
    await press_create(user)
    assert len(FlakyApi.requests) == 1

    now[0] += handlers.IDEMPOTENCY_SAFE_SECONDS + 1
    await user.press(ui.DRAFT_CREATE)
    assert len(FlakyApi.requests) == 1, "nothing is sent with the warning"
    assert "About a minute has passed" in user.last_text and "My Pastes" in user.last_text

    await user.press(ui.DRAFT_CREATE)  # the user checked and chose to go ahead
    assert len(FlakyApi.requests) == 2
    assert FlakyApi.requests[0]["idempotency_key"] == FlakyApi.requests[1]["idempotency_key"]


async def test_retry_within_the_window_is_sent_without_a_warning(user, monkeypatch):
    from pasterlink_bot import handlers

    now = [1000.0]
    monkeypatch.setattr(handlers, "_clock", lambda: now[0])
    FlakyApi.mode = "hang"
    await press_create(user)
    now[0] += handlers.IDEMPOTENCY_SAFE_SECONDS - 1
    await user.press(ui.DRAFT_CREATE)
    assert len(FlakyApi.requests) == 2 and "About a minute" not in user.all_text()



async def test_window_is_measured_from_the_first_ambiguous_failure(user, monkeypatch):
    from pasterlink_bot import handlers

    now = [1000.0]
    monkeypatch.setattr(handlers, "_clock", lambda: now[0])
    FlakyApi.mode = "503"
    await press_create(user)
    now[0] += 30
    await user.press(ui.DRAFT_CREATE)  # second failure must not restart the clock
    now[0] += 30
    await user.press(ui.DRAFT_CREATE)
    assert len(FlakyApi.requests) == 2 and "About a minute has passed" in user.last_text


async def test_window_starts_when_the_request_was_sent_not_when_it_failed(user, monkeypatch):
    from pasterlink import APITimeoutError

    from pasterlink_bot import handlers
    from pasterlink_bot.api import Api

    now = [1000.0]
    monkeypatch.setattr(handlers, "_clock", lambda: now[0])

    async def slow_timeout(self, *args, **kwargs):
        now[0] += 15  # the request hangs until the 15-second timeout
        raise APITimeoutError("Request timed out.")

    monkeypatch.setattr(Api, "create_paste", slow_timeout)
    await press_create(user)
    assert "can't rule it out" in user.last_text

    # 36 s after the failure, but 51 s after the request was sent: already outside the safe window.
    now[0] += 36
    await user.press(ui.DRAFT_CREATE)
    assert "About a minute has passed" in user.last_text
