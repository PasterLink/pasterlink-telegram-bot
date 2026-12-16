"""The PasterLink adapter: SDK calls run off the event loop and errors become safe messages."""

import asyncio
import threading

import pytest
from pasterlink import (
    APIConnectionError,
    APIError,
    APITimeoutError,
    AuthenticationError,
    NotFoundError,
    PasterLink,
    PermissionDeniedError,
    RateLimitError,
    ServerError,
    ValidationError,
)

from pasterlink_bot import __version__
from pasterlink_bot.api import Api, PasteFields, user_message, validation_messages

from .conftest import CREATOR, REGULAR, add_paste, mock_pastes


async def test_profile_create_list_get_update_delete(api):
    profile = await api.verify_api_key(CREATOR)
    assert profile.is_creator and profile.name == "Test Creator"

    created = await api.create_paste(CREATOR, PasteFields(body="hi", title="T", password="pw", as_button=True), "k-1")
    assert created.title == "T" and created.password_protected and created.as_button

    page = await api.list_pastes(CREATOR, 1)
    assert [p.slug for p in page.items] == [created.slug] and page.total == 1

    fetched = await api.get_paste(CREATOR, created.slug)
    assert fetched.url == created.url

    updated = await api.update_paste(CREATOR, created.slug, PasteFields(clear_title=True, clear_password=True))
    assert updated.title is None and not updated.password_protected

    await api.delete_paste(CREATOR, created.slug)
    assert created.slug not in mock_pastes()


async def test_same_idempotency_key_creates_one_paste(api):
    a = await api.create_paste(CREATOR, PasteFields(body="once"), "same-key")
    b = await api.create_paste(CREATOR, PasteFields(body="once"), "same-key")
    assert a.slug == b.slug and len(mock_pastes()) == 1


async def test_errors_keep_sdk_types(api):
    with pytest.raises(AuthenticationError):
        await api.verify_api_key("wrong-key-0000000000")
    with pytest.raises(PermissionDeniedError):
        await api.verify_api_key(REGULAR)
    with pytest.raises(NotFoundError):
        await api.get_paste(CREATOR, "otherUs1")
    with pytest.raises(ValidationError):
        await api.create_paste(CREATOR, PasteFields(body=""), "k-2")


async def test_unsafe_slugs_are_refused_without_a_request(api):
    for slug in ("../profile", "a/b", "a?b=1", "", "ünï"):
        with pytest.raises(NotFoundError):
            await api.get_paste(CREATOR, slug)
    assert api.calls == []


async def test_unreachable_api_is_a_connection_error(sleeps):
    from .conftest import RecordingApi

    api = RecordingApi("http://127.0.0.1:9/api/v1", sleeps)
    with pytest.raises(APIConnectionError):
        await api.list_pastes(CREATOR)


async def test_calls_run_in_a_worker_thread():
    seen: list[str] = []

    class Fake:
        def list_pastes(self, page):
            seen.append(threading.current_thread().name)
            return "page"

    api = Api("https://pasterlink.com/api/v1", client_factory=lambda key: Fake())  # type: ignore[arg-type,return-value]
    assert await api.list_pastes("k") == "page"
    assert seen and seen[0] != threading.main_thread().name


async def test_slow_calls_do_not_block_other_users():
    started = threading.Event()
    release = threading.Event()

    class Slow:
        def list_pastes(self, page):
            started.set()
            release.wait(5)
            return "slow"

        def get_profile(self):
            return "fast"

    api = Api("https://pasterlink.com/api/v1", client_factory=lambda key: Slow())  # type: ignore[arg-type,return-value]
    slow = asyncio.create_task(api.list_pastes("k1"))
    await asyncio.to_thread(started.wait, 5)
    assert await asyncio.wait_for(api.verify_api_key("k2"), 2) == "fast"
    release.set()
    assert await slow == "slow"


def test_default_client_settings():
    client = Api("https://pasterlink.com/api/v1")._default_client("plk_live_" + "a" * 20)
    assert isinstance(client, PasterLink)
    assert client.base_url == "https://pasterlink.com/api/v1"
    assert client.max_retries == 1 and client.max_retry_wait <= 5 and client.timeout <= 20
    assert client.user_agent.startswith(f"pasterlink-telegram-bot/{__version__} pasterlink-python/")


def test_repr_has_no_keys():
    assert "plk" not in repr(Api("https://pasterlink.com/api/v1"))
    assert "secret" not in repr(PasteFields(body="b", password="secret"))


@pytest.mark.parametrize(
    "fields, expected",
    [
        (PasteFields(title="T"), {"title": "T"}),
        (PasteFields(clear_title=True), {"title": None}),
        (PasteFields(password="p"), {"password": "p"}),
        (PasteFields(clear_password=True), {"password": None}),
        (PasteFields(as_button=False), {"as_button": False}),
        (PasteFields(body="b"), {"body": "b"}),
    ],
)
def test_update_sends_only_changed_fields(fields, expected):
    assert fields.update_kwargs() == expected


@pytest.mark.parametrize(
    "exc, fragment",
    [
        (RateLimitError("x", retry_after=30), "30 seconds"),
        (RateLimitError("x", retry_after=600), "about 10 minutes"),
        (RateLimitError("x"), "try again later"),
        (AuthenticationError("x", status_code=401), "rejected the API key"),
        (PermissionDeniedError("x", status_code=403), "1,000 total views"),
        (NotFoundError("x", status_code=404), "not found"),
        (ValidationError("x", status_code=422), "did not accept"),
        (ServerError("x", status_code=503), "having trouble"),
        (APITimeoutError("x"), "did not answer in time"),
        (APIConnectionError("x"), "could not be reached"),
        (APIError("x", status_code=418), "unexpected"),
    ],
)
def test_user_messages_are_safe_and_specific(exc, fragment):
    message = user_message(exc)
    assert fragment in message
    assert "http" not in message and "x" != message


def test_validation_messages_are_bounded():
    exc = ValidationError("x", status_code=422, details={"body": ["Too long." * 50, "Too long." * 50], "title": ["Bad."]})
    messages = validation_messages(exc)
    assert len(messages) == 2 and all(len(m) <= 200 for m in messages)


async def test_seeded_paste_is_visible_through_the_api(api):
    slug = add_paste(title="Seed")
    assert (await api.get_paste(CREATOR, slug)).title == "Seed"
