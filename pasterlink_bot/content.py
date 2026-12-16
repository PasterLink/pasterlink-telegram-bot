"""Turning Telegram input into paste fields. Kept separate so documents/files can be added later.

Nothing here truncates: input that does not fit is rejected with a message.
"""

from __future__ import annotations

from typing import Any

# Telegram caps one text message at 4096 characters; PasterLink caps a body at 500,000.
TELEGRAM_TEXT_LIMIT = 4096
PASTERLINK_BODY_LIMIT = 500_000
TITLE_LIMIT = 255
PASSWORD_LIMIT = 255


class UnsupportedContent(Exception):
    def __init__(self, user_message: str):
        self.user_message = user_message
        super().__init__(user_message)


def paste_body_from_message(message: Any) -> str:
    """Accepts a plain Telegram text message. Raises UnsupportedContent for anything else."""
    text = getattr(message, "text", None)
    if text is None:
        if getattr(message, "document", None) is not None:
            raise UnsupportedContent("Files aren't supported yet. Please send the paste content as a text message.")
        raise UnsupportedContent("Please send the paste content as a text message.")
    return validate_body(text)


def validate_body(text: str) -> str:
    if not text.strip():
        raise UnsupportedContent("The paste content can't be empty.")
    if len(text) > PASTERLINK_BODY_LIMIT:
        raise UnsupportedContent(f"The paste content is too long (maximum {PASTERLINK_BODY_LIMIT:,} characters).")
    return text


def validate_title(text: str | None) -> str:
    title = (text or "").strip()
    if not title:
        raise UnsupportedContent("The title can't be empty.")
    if "\n" in title:
        raise UnsupportedContent("The title must be a single line.")
    if len(title) > TITLE_LIMIT:
        raise UnsupportedContent(f"The title is too long (maximum {TITLE_LIMIT} characters).")
    return title


def validate_password(text: str | None) -> str:
    password = text or ""
    if not password.strip():
        raise UnsupportedContent("The password can't be empty.")
    if len(password) > PASSWORD_LIMIT:
        raise UnsupportedContent(f"The password is too long (maximum {PASSWORD_LIMIT} characters).")
    return password


def looks_like_api_key(text: str | None) -> bool:
    return text is not None and text.strip().startswith("plk_")
