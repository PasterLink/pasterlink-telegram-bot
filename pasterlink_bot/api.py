"""The only module that talks to PasterLink, through the official `pasterlink` package.

The SDK is synchronous, so each call runs in a worker thread. Errors keep the
SDK's exception types; `user_message()` turns them into text that is safe to
show in Telegram: no URLs, headers, response bodies or stack traces.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from pasterlink import (
    NOT_GIVEN,
    APIConnectionError,
    APIError,
    APITimeoutError,
    AuthenticationError,
    NotFoundError,
    Paste,
    PastePage,
    PasterLink,
    PasterLinkError,
    PermissionDeniedError,
    Profile,
    RateLimitError,
    ServerError,
    ValidationError,
)

from . import __version__

log = logging.getLogger(__name__)

T = TypeVar("T")

REQUEST_TIMEOUT_SECONDS = 15.0
# Keep the chat responsive: wait out only short rate limits, then tell the user.
MAX_RETRY_WAIT_SECONDS = 3.0
# Paste creation is never repeated after an ambiguous failure (timeout, dropped
# connection, 5xx): the SDK retries a POST only after a 429 or a connection that was
# never opened. The bot adds no retry loop of its own; the user presses Create again,
# with the same idempotency key, which PasterLink honours for 60 seconds (successful
# results only, no locking), so a manual retry lowers the risk of a duplicate but does
# not remove it. See "Retrying a failed create" in the README and
# tests/test_create_retries.py.

__all__ = ["Api", "PasteFields", "user_message", "Paste", "PastePage", "Profile"]


@dataclass(frozen=True)
class PasteFields:
    """Fields PasterLink accepts on create and update. None means "leave unchanged / not sent"."""

    body: str | None = None
    title: str | None = None
    clear_title: bool = False
    password: str | None = None
    clear_password: bool = False
    as_button: bool | None = None

    def __repr__(self) -> str:
        return (
            f"PasteFields(body={'<set>' if self.body is not None else None}, title={self.title!r}, "
            f"clear_title={self.clear_title}, password={'<set>' if self.password else None}, "
            f"clear_password={self.clear_password}, as_button={self.as_button})"
        )

    def update_kwargs(self) -> dict[str, Any]:
        """Arguments for `PasterLink.update_paste`: only the fields that change."""
        kwargs: dict[str, Any] = {}
        if self.body is not None:
            kwargs["body"] = self.body
        if self.clear_title:
            kwargs["title"] = None
        elif self.title is not None:
            kwargs["title"] = self.title
        if self.clear_password:
            kwargs["password"] = None
        elif self.password:
            kwargs["password"] = self.password
        if self.as_button is not None:
            kwargs["as_button"] = self.as_button
        return kwargs


class Api:
    """Async facade over the SDK. One SDK client per call, holding that user's key."""

    def __init__(self, api_url: str, *, client_factory: Callable[[str], PasterLink] | None = None):
        self.api_url = api_url
        self._factory = client_factory or self._default_client

    def __repr__(self) -> str:
        return f"Api(api_url={self.api_url!r})"

    def _default_client(self, api_key: str) -> PasterLink:
        client = PasterLink(
            api_key, base_url=self.api_url, timeout=REQUEST_TIMEOUT_SECONDS,
            max_retries=1, max_retry_wait=MAX_RETRY_WAIT_SECONDS,
        )
        client.user_agent = f"pasterlink-telegram-bot/{__version__} {client.user_agent}"
        return client

    async def _call(self, op: str, api_key: str, fn: Callable[[PasterLink], T]) -> T:
        def run() -> T:
            return fn(self._factory(api_key))

        try:
            result = await asyncio.to_thread(run)
        except APIError as exc:
            log.warning("api_call op=%s status=%s code=%s", op, exc.status_code, exc.code)
            raise
        except PasterLinkError as exc:
            log.warning("api_call op=%s outcome=%s", op, type(exc).__name__)
            raise
        log.info("api_call op=%s outcome=ok", op)
        return result

    async def verify_api_key(self, api_key: str) -> Profile:
        return await self._call("verify_api_key", api_key, lambda c: c.get_profile())

    async def create_paste(self, api_key: str, fields: PasteFields, idempotency_key: str) -> Paste:
        return await self._call("create_paste", api_key, lambda c: c.create_paste(
            fields.body or "", title=fields.title, password=fields.password or None,
            as_button=fields.as_button, idempotency_key=idempotency_key,
        ))

    async def list_pastes(self, api_key: str, page: int = 1) -> PastePage:
        return await self._call("list_pastes", api_key, lambda c: c.list_pastes(page))

    async def get_paste(self, api_key: str, slug: str) -> Paste:
        slug = _checked_slug(slug)
        return await self._call("get_paste", api_key, lambda c: c.get_paste(slug))

    async def update_paste(self, api_key: str, slug: str, fields: PasteFields) -> Paste:
        slug = _checked_slug(slug)
        kwargs = fields.update_kwargs()
        return await self._call("update_paste", api_key, lambda c: c.update_paste(
            slug, **{k: kwargs.get(k, NOT_GIVEN) for k in ("body", "title", "password", "as_button")}
        ))

    async def delete_paste(self, api_key: str, slug: str) -> None:
        slug = _checked_slug(slug)
        await self._call("delete_paste", api_key, lambda c: c.delete_paste(slug))


def _checked_slug(slug: str) -> str:
    # Slugs are [A-Za-z0-9-]; refuse anything else instead of building an odd URL.
    if not slug or not all(c.isascii() and (c.isalnum() or c == "-") for c in slug):
        raise NotFoundError("Not found.", status_code=404, code="NOT_FOUND")
    return slug


def user_message(exc: PasterLinkError) -> str:
    """A short explanation that is safe to show in Telegram."""
    if isinstance(exc, RateLimitError):
        if exc.retry_after:
            seconds = round(exc.retry_after)
            wait = f"{seconds} seconds" if seconds < 120 else f"about {max(1, round(seconds / 60))} minutes"
            return f"You're doing that too often. Please try again in {wait}."
        return "You're doing that too often. Please try again later."
    if isinstance(exc, AuthenticationError):
        return "PasterLink rejected the API key. It may be wrong, expired or revoked."
    if isinstance(exc, PermissionDeniedError):
        return ("PasterLink refused this action. API access requires Creator Mode, "
                "which unlocks when your pastes reach 1,000 total views.")
    if isinstance(exc, NotFoundError):
        return "That paste was not found on PasterLink. It may have been deleted."
    if isinstance(exc, ValidationError):
        return "PasterLink did not accept the paste."
    if isinstance(exc, ServerError):
        return "PasterLink is having trouble right now. Please try again later."
    if isinstance(exc, APITimeoutError):
        return "PasterLink did not answer in time. Please try again in a moment."
    if isinstance(exc, APIConnectionError):
        return "PasterLink could not be reached. Please try again in a moment."
    return "PasterLink returned an unexpected error. Please try again later."


def validation_messages(exc: ValidationError) -> list[str]:
    """Field messages from a 422. They describe the input, never secrets."""
    messages: list[str] = []
    for value in exc.details.values():
        for message in value if isinstance(value, list) else [value]:
            if isinstance(message, str) and message[:200] not in messages:
                messages.append(message[:200])
    return messages[:5]
