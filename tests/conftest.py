from __future__ import annotations

import sys
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).parent))

import mock_server  # noqa: E402

from pasterlink import PasterLink  # noqa: E402
from pasterlink_bot import handlers  # noqa: E402
from pasterlink_bot.api import Api  # noqa: E402
from pasterlink_bot.crypto import SecretBox  # noqa: E402
from pasterlink_bot.service import BotService  # noqa: E402
from pasterlink_bot.storage import Storage  # noqa: E402

CREATOR, REGULAR, LIMITED = mock_server.CREATOR, mock_server.REGULAR, mock_server.LIMITED
# Shaped like a real key, for storage and redaction tests that never reach an API.
API_KEY = "plk_live_" + "k" * 64
USER_A = 111111111
USER_B = 222222222


@pytest.fixture(scope="session")
def mock_url() -> Iterator[str]:
    server = mock_server.serve(0)
    host, port = server.server_address[:2]
    yield f"http://{host}:{port}/api/v1"
    server.shutdown()


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # Never let a developer's real key, URL or bot token leak into a test.
    for name in ("PASTERLINK_API_KEY", "PASTERLINK_API_URL", "BOT_TOKEN", "BOT_ENCRYPTION_KEY",
                 "ALLOWED_TELEGRAM_USER_IDS", "DATABASE_PATH", "HEALTH_FILE", "LOG_LEVEL"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def reset(mock_url: str) -> None:
    root = mock_url.removesuffix("/api/v1")
    urllib.request.urlopen(urllib.request.Request(root + "/__reset", method="POST"), timeout=5).close()


@pytest.fixture
def sleeps() -> list[float]:
    return []


class RecordingApi(Api):
    """The real Api against the mock server; SDK clients record retry waits instead of sleeping."""

    def __init__(self, api_url: str, sleeps: list[float]):
        super().__init__(api_url)
        self.sleeps = sleeps
        self.calls: list[str] = []

    def _default_client(self, api_key: str) -> PasterLink:
        client = super()._default_client(api_key)
        client._sleep = self.sleeps.append
        return client

    async def _call(self, op, api_key, fn):  # type: ignore[no-untyped-def]
        self.calls.append(op)
        return await super()._call(op, api_key, fn)


@pytest.fixture
def api(mock_url: str, reset: None, sleeps: list[float]) -> RecordingApi:
    return RecordingApi(mock_url, sleeps)


@pytest.fixture
def key() -> str:
    return Fernet.generate_key().decode()


@pytest.fixture
def box(key: str) -> SecretBox:
    return SecretBox(key)


@pytest.fixture
def db_path(tmp_path: Path) -> str:
    return str(tmp_path / "bot.sqlite3")


@pytest.fixture
def storage(db_path: str, box: SecretBox) -> Iterator[Storage]:
    s = Storage(db_path, box)
    yield s
    s.close()


@pytest.fixture
def service(storage: Storage, api: RecordingApi) -> BotService:
    return BotService(storage, api, allowed_user_ids=None)  # public mode; the allowlist has its own tests


def add_paste(owner: int = mock_server.OWNER_ID, title: str | None = "Seeded", slug: str | None = None) -> str:
    """Puts a paste straight into the mock's state and returns its slug."""
    with mock_server.STATE.lock:
        return mock_server.STATE._insert(owner, title, "<p>seeded</p>", slug=slug)["slug"]


def mock_pastes() -> dict[str, dict[str, Any]]:
    return {slug: p for slug, p in mock_server.STATE.pastes.items() if p["owner"] == mock_server.OWNER_ID}


class TelegramUser:
    """Drives the real handlers with fake Telegram updates and records what the bot shows."""

    def __init__(self, user_id: int, bot_data: dict[str, Any], chat_type: str = "private"):
        self.user_id = user_id
        self.user_data: dict[str, Any] = {}
        self.bot_data = bot_data
        self.chat_type = chat_type
        self.outputs: list[tuple[str, Any]] = []
        self.deleted_messages: list[str] = []
        self.answers: list[str | None] = []

    def _record(self, text: str, reply_markup: Any = None, **_: Any) -> None:
        self.outputs.append((text, reply_markup))

    def _update(self, *, text: str | None = None, data: str | None = None, document: Any = None, delete_fails: bool = False):
        chat = SimpleNamespace(type=self.chat_type, id=self.user_id, send_message=AsyncMock(side_effect=self._record))

        async def delete() -> bool:
            if delete_fails:
                from telegram.error import BadRequest

                raise BadRequest("Message can't be deleted")
            self.deleted_messages.append(text or "")
            return True

        message = SimpleNamespace(text=text, document=document, delete=delete, reply_text=AsyncMock(side_effect=self._record))
        query = None
        if data is not None:

            async def answer(text: str | None = None, **_: Any) -> None:
                self.answers.append(text)

            query = SimpleNamespace(data=data, answer=answer, edit_message_text=AsyncMock(side_effect=self._record))
        return SimpleNamespace(
            effective_user=SimpleNamespace(id=self.user_id),
            effective_chat=chat,
            effective_message=message,
            callback_query=query,
        )

    def _context(self):
        return SimpleNamespace(user_data=self.user_data, bot_data=self.bot_data)

    async def start(self) -> None:
        await handlers.start(self._update(text="/start"), self._context())

    async def help(self) -> None:
        await handlers.help_command(self._update(text="/help"), self._context())

    async def cancel(self) -> None:
        await handlers.cancel(self._update(text="/cancel"), self._context())

    async def press(self, data: str) -> None:
        await handlers.on_callback(self._update(data=data), self._context())

    async def send(self, text: str | None = None, **kwargs: Any) -> None:
        await handlers.on_message(self._update(text=text, **kwargs), self._context())

    @property
    def last_text(self) -> str:
        return self.outputs[-1][0]

    def buttons(self) -> dict[str, str]:
        """label -> callback_data (or url) of the last keyboard shown."""
        markup = self.outputs[-1][1]
        if markup is None:
            return {}
        return {b.text: (b.callback_data or b.url) for row in markup.inline_keyboard for b in row}

    def button(self, label_start: str) -> str:
        for label, data in self.buttons().items():
            if label.startswith(label_start):
                return data
        raise AssertionError(f"No button starting with {label_start!r} in {list(self.buttons())}")

    def all_text(self) -> str:
        return "\n".join(text for text, _ in self.outputs)


@pytest.fixture
def bot_data(service: BotService) -> dict[str, Any]:
    return {handlers.SERVICE_KEY: service}


@pytest.fixture
def user_a(bot_data: dict[str, Any]) -> TelegramUser:
    return TelegramUser(USER_A, bot_data)


@pytest.fixture
def user_b(bot_data: dict[str, Any]) -> TelegramUser:
    return TelegramUser(USER_B, bot_data)


async def connect(user: TelegramUser, key: str = CREATOR) -> None:
    from pasterlink_bot import ui

    await user.press(ui.CONNECT)
    await user.send(key)
