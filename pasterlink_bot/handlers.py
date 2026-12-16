"""Telegram handlers: a small explicit state machine on top of context.user_data.

In-memory state (drafts, pending input, delete confirmations, slug refs) is only
convenience. After a restart it is empty, and stale buttons or messages are
answered with a friendly "expired" reply. Credentials live encrypted in SQLite;
pastes live only on PasterLink and are fetched with the user's own API key.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
import uuid
from html import escape
from collections.abc import Awaitable, Callable
from typing import Any

from telegram import Update
from telegram.constants import ChatType, ParseMode
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from pasterlink import (
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    NotFoundError,
    PasterLinkError,
    ServerError,
    ValidationError,
)

from . import ui
from .api import PasteFields, user_message, validation_messages
from .content import (
    UnsupportedContent,
    looks_like_api_key,
    paste_body_from_message,
    validate_body,
    validate_password,
    validate_title,
)
from .service import BotService, NotAllowed, ServiceError

log = logging.getLogger(__name__)

SERVICE_KEY = "service"
LOCKS_KEY = "user_locks"

AWAIT = "awaiting"
DRAFT = "draft"
CONFIRM = "confirm"
REFS = "slug_refs"

# PasterLink replays the result of a create for 60 seconds when the same Idempotency-Key
# is sent again. The bot counts from the moment the first uncertain attempt was sent and
# stops relying on the window 10 seconds early, to allow for latency and clock drift.
IDEMPOTENCY_SAFE_SECONDS = 50
# Failures after which the paste may exist even though no answer arrived.
AMBIGUOUS_CREATE_ERRORS = (APITimeoutError, APIConnectionError, ServerError)
_clock = time.monotonic

# Longest slug placed directly in callback data; longer ones use a short in-memory ref.
MAX_INLINE_SLUG = 40
MAX_REFS = 200

Ctx = ContextTypes.DEFAULT_TYPE


class Expired(Exception):
    """A button or pending action refers to state that no longer exists (e.g. after a restart)."""


def service(context: Ctx) -> BotService:
    return context.bot_data[SERVICE_KEY]


def _lock(context: Ctx, user_id: int) -> asyncio.Lock:
    locks: dict[int, asyncio.Lock] = context.bot_data.setdefault(LOCKS_KEY, {})
    return locks.setdefault(user_id, asyncio.Lock())


def _is_private(update: Update) -> bool:
    return update.effective_chat is not None and update.effective_chat.type == ChatType.PRIVATE


# -- output helpers ---------------------------------------------------------------


async def show(update: Update, screen: ui.Screen, *, new_message: bool = False) -> None:
    text, markup = screen
    query = update.callback_query
    if query is not None and not new_message:
        try:
            await query.edit_message_text(
                text, reply_markup=markup, parse_mode=ParseMode.HTML, disable_web_page_preview=True
            )
            return
        except BadRequest as exc:
            if "not modified" in str(exc).lower():
                return
            # The original message is too old or gone: fall through to a new message.
    await update.effective_chat.send_message(
        text, reply_markup=markup, parse_mode=ParseMode.HTML, disable_web_page_preview=True
    )


def error_screen(exc: Exception, *, back: ui.Markup | None = None) -> ui.Screen:
    markup = back or ui.back_home()
    if isinstance(exc, (ServiceError, UnsupportedContent)):
        return f"⚠️ {exc.user_message}", markup
    if isinstance(exc, AuthenticationError):
        return (
            "⚠️ PasterLink rejected your saved API key. It may have been revoked or expired.\n\n"
            "Open 👤 Account, disconnect, and connect again with a new key.",
            ui.Markup([[ui.Btn("👤 Account", callback_data=ui.ACCOUNT)], [ui.Btn("⬅️ Main menu", callback_data=ui.HOME)]]),
        )
    if isinstance(exc, NotFoundError):
        return f"⚠️ {user_message(exc)}", ui.Markup(
            [[ui.Btn("📋 My Pastes", callback_data=ui.MINE)], [ui.Btn("⬅️ Main menu", callback_data=ui.HOME)]]
        )
    if isinstance(exc, ValidationError):
        details = "".join(f"\n• {escape(m)}" for m in validation_messages(exc))
        return f"⚠️ {user_message(exc)}{details}", markup
    if isinstance(exc, PasterLinkError):
        return f"⚠️ {user_message(exc)}", markup
    return "⚠️ Something went wrong. Please try again.", markup


async def _delete_message_quietly(update: Update) -> bool:
    try:
        await update.effective_message.delete()
        return True
    except TelegramError:
        return False


# -- refs for paste slugs ---------------------------------------------------------


def slug_ref(context: Ctx, slug: str) -> str:
    if len(slug) <= MAX_INLINE_SLUG:
        return slug
    refs: dict[str, str] = context.user_data.setdefault(REFS, {})
    for ref, known in refs.items():
        if known == slug:
            return ref
    if len(refs) >= MAX_REFS:
        refs.pop(next(iter(refs)))
    ref = "~" + secrets.token_hex(4)
    refs[ref] = slug
    return ref


def resolve_slug(context: Ctx, ref: str) -> str:
    if not ref.startswith("~"):
        return ref
    slug = context.user_data.get(REFS, {}).get(ref)
    if slug is None:
        raise Expired()
    return slug


# -- commands -------------------------------------------------------------------------


async def start(update: Update, context: Ctx) -> None:
    if not _is_private(update):
        await update.effective_message.reply_text("Please talk to me in a private chat.")
        return
    if not service(context).is_allowed(update.effective_user.id):
        # Logged so the owner can find a user id to add to ALLOWED_TELEGRAM_USER_IDS.
        log.info("access_denied tg_user=%s", update.effective_user.id)
        await show(update, ui.not_allowed_screen())
        return
    context.user_data.pop(AWAIT, None)
    context.user_data.pop(CONFIRM, None)
    await show(update, ui.main_menu(service(context).connection(update.effective_user.id)))


async def help_command(update: Update, context: Ctx) -> None:
    if not service(context).is_allowed(update.effective_user.id):
        await show(update, ui.not_allowed_screen())
        return
    await show(update, ui.help_screen())


async def cancel(update: Update, context: Ctx) -> None:
    if not _is_private(update) or not service(context).is_allowed(update.effective_user.id):
        return
    _reset(context)
    await update.effective_message.reply_text("Cancelled.")
    await show(update, ui.main_menu(service(context).connection(update.effective_user.id)))


def _reset(context: Ctx) -> None:
    for key in (AWAIT, DRAFT, CONFIRM):
        context.user_data.pop(key, None)


# -- callback router -----------------------------------------------------------------


async def on_callback(update: Update, context: Ctx) -> None:
    query = update.callback_query
    if not _is_private(update):
        await query.answer("Please use the bot in a private chat.", show_alert=True)
        return

    user_id = update.effective_user.id
    if not service(context).is_allowed(user_id):
        await query.answer(NotAllowed.user_message, show_alert=True)
        return
    lock = _lock(context, user_id)
    if lock.locked():
        # Duplicate press while the previous action is still running.
        await query.answer("Still working on your previous request…")
        return

    async with lock:
        await query.answer()
        data = query.data or ""
        try:
            await _route(update, context, data)
        except Expired:
            _reset(context)
            await show(
                update,
                ("⌛ This button has expired. Please start again.", ui.back_home()),
                new_message=True,
            )
        except (PasterLinkError, ServiceError, UnsupportedContent) as exc:
            await show(update, error_screen(exc), new_message=True)
        except Exception:
            log.exception("callback_failed tg_user=%s action=%s", user_id, data.split(":")[:2])
            await show(update, ("⚠️ Something went wrong. Please try again.", ui.back_home()), new_message=True)


async def _route(update: Update, context: Ctx, data: str) -> None:
    svc = service(context)
    user_id = update.effective_user.id

    simple: dict[str, Callable[[], Awaitable[None]]] = {
        ui.HOME: lambda: _home(update, context),
        ui.CANCEL: lambda: _cancel_cb(update, context),
        ui.HELP: lambda: show(update, ui.help_screen()),
        ui.ACCOUNT: lambda: show(update, ui.account_screen(svc.connection(user_id))),
        ui.CONNECT: lambda: _connect_start(update, context),
        ui.DISCONNECT: lambda: _disconnect(update, context),
        ui.CREATE: lambda: _create_start(update, context),
        ui.MINE: lambda: _my_pastes(update, context),
        ui.DRAFT_TITLE: lambda: _draft_ask(update, context, "draft_title", "title"),
        ui.DRAFT_PASSWORD: lambda: _draft_ask(update, context, "draft_password", "password"),
        ui.DRAFT_NO_PASSWORD: lambda: _draft_set(update, context, password=None),
        ui.DRAFT_TOGGLE_BUTTON: lambda: _draft_toggle_button(update, context),
        ui.DRAFT_CREATE: lambda: _draft_create(update, context),
    }
    if data in simple:
        await simple[data]()
        return

    parts = data.split(":")
    if len(parts) >= 3 and parts[0] == ui.PASTE:
        await _route_paste(update, context, parts[1], parts[2], parts[3] if len(parts) > 3 else None)
        return

    raise Expired()


async def _home(update: Update, context: Ctx) -> None:
    context.user_data.pop(AWAIT, None)
    context.user_data.pop(CONFIRM, None)
    await show(update, ui.main_menu(service(context).connection(update.effective_user.id)))


async def _cancel_cb(update: Update, context: Ctx) -> None:
    _reset(context)
    await show(update, ui.main_menu(service(context).connection(update.effective_user.id)))


# -- connect / disconnect ---------------------------------------------------------------


async def _connect_start(update: Update, context: Ctx) -> None:
    conn = service(context).connection(update.effective_user.id)
    if conn.connected:
        await show(update, ui.account_screen(conn))
        return
    context.user_data[AWAIT] = {"kind": "api_key"}
    await show(update, ui.connect_prompt())


async def _disconnect(update: Update, context: Ctx) -> None:
    service(context).disconnect(update.effective_user.id)
    context.user_data.pop(REFS, None)
    await show(update, ui.disconnected_screen())


async def _receive_api_key(update: Update, context: Ctx) -> None:
    # Delete first: the plaintext key must not stay in the chat, whatever happens next.
    deleted = await _delete_message_quietly(update)
    text = (update.effective_message.text or "").strip()
    warn = "" if deleted else "\n\n⚠️ I couldn't delete your message. Please delete it yourself."

    if not text or any(c.isspace() for c in text) or not 16 <= len(text) <= 256:
        await show(update, ("⚠️ That doesn't look like a PasterLink API key. Send the key exactly as shown on PasterLink." + warn, ui.cancel_only()))
        return

    try:
        account = await service(context).connect(update.effective_user.id, text)
    except (ServiceError, PasterLinkError) as exc:
        if isinstance(exc, NotAllowed):
            context.user_data.pop(AWAIT, None)
            await show(update, ui.not_allowed_screen())
            return
        screen = error_screen(exc)
        await show(update, (screen[0] + "\n\nSend another key, or cancel." + warn, ui.cancel_only()))
        return

    context.user_data.pop(AWAIT, None)
    context.user_data.pop(DRAFT, None)
    text_, markup = ui.connected_screen(account.name)
    await show(update, (text_ + warn, markup))


# -- create -------------------------------------------------------------------------------


async def _create_start(update: Update, context: Ctx) -> None:
    context.user_data.pop(DRAFT, None)
    context.user_data.pop(CONFIRM, None)
    if not service(context).connection(update.effective_user.id).connected:
        # Pastes are always created in the user's own account: connect first.
        await _connect_start(update, context)
        return
    context.user_data[AWAIT] = {"kind": "content"}
    await show(update, ui.content_prompt())


def _draft(context: Ctx) -> ui.Draft:
    draft = context.user_data.get(DRAFT)
    if draft is None:
        raise Expired()
    return draft


async def _draft_ask(update: Update, context: Ctx, kind: str, what: str) -> None:
    _draft(context)
    context.user_data[AWAIT] = {"kind": kind}
    await show(update, ui.input_prompt(what))


async def _draft_set(update: Update, context: Ctx, **changes: Any) -> None:
    draft = _draft(context)
    for key, value in changes.items():
        setattr(draft, key, value)
    context.user_data.pop(AWAIT, None)
    await show(update, ui.draft_screen(draft))


async def _draft_toggle_button(update: Update, context: Ctx) -> None:
    await _draft_set(update, context, as_button=not _draft(context).as_button)


async def _draft_create(update: Update, context: Ctx) -> None:
    # Taking the draft out first makes a second "Create" press a no-op, not a second paste.
    draft: ui.Draft | None = context.user_data.pop(DRAFT, None)
    if draft is None:
        raise Expired()
    context.user_data.pop(AWAIT, None)

    if (
        draft.ambiguous_since is not None
        and not draft.window_warning_shown
        and _clock() - draft.ambiguous_since > IDEMPOTENCY_SAFE_SECONDS
    ):
        # The idempotency key no longer protects against a duplicate: warn once before sending.
        draft.window_warning_shown = True
        context.user_data[DRAFT] = draft
        await show(update, ui.draft_screen(draft, note=ui.WINDOW_PASSED_NOTE))
        return

    fields = PasteFields(body=draft.body, title=draft.title, password=draft.password, as_button=draft.as_button)
    user_id = update.effective_user.id
    sent_at = _clock()
    try:
        paste = await service(context).create_paste(user_id, fields, draft.idempotency_key)
    except (PasterLinkError, ServiceError) as exc:
        # Never retried automatically. The draft keeps its idempotency key, so a manual retry
        # within PasterLink's 60-second window returns the original paste instead of a copy.
        context.user_data[DRAFT] = draft
        text, _ = error_screen(exc)
        if isinstance(exc, AMBIGUOUS_CREATE_ERRORS):
            if draft.ambiguous_since is None:
                draft.ambiguous_since = sent_at
            text += "\n\n" + ui.IDEMPOTENCY_WINDOW_NOTE
        await show(update, ui.draft_screen(draft, note=text))
        return

    await show(update, ui.created_screen(paste, slug_ref(context, paste.slug)))


# -- my pastes ---------------------------------------------------------------------------


async def _my_pastes(update: Update, context: Ctx) -> None:
    await _paste_list(update, context, 1)


async def _paste_list(update: Update, context: Ctx, page: int) -> None:
    svc = service(context)
    user_id = update.effective_user.id
    result = await svc.list_pastes(user_id, page)
    if page > 1 and not result.items and result.last_page < page:
        # The list shrank (e.g. after a delete): show the last page that exists.
        result = await svc.list_pastes(user_id, max(1, result.last_page))
    refs = [slug_ref(context, p.slug) for p in result.items]
    await show(update, ui.paste_list(result, refs))


# -- paste actions -------------------------------------------------------------------------


async def _route_paste(update: Update, context: Ctx, action: str, ref: str, extra: str | None) -> None:
    if action == "l":
        await _paste_list(update, context, _int(ref))
        return
    handlers = {
        "v": lambda: _paste_view(update, context, ref),
        "e": lambda: _edit_menu(update, context, ref),
        "ef": lambda: _edit_field(update, context, ref, extra),
        "d": lambda: _delete_ask(update, context, ref),
        "dy": lambda: _delete_confirmed(update, context, ref, extra),
    }
    if action not in handlers:
        raise Expired()
    await handlers[action]()


def _int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise Expired() from None
    if number < 1:
        raise Expired()
    return number


async def _paste_view(update: Update, context: Ctx, ref: str) -> None:
    context.user_data.pop(AWAIT, None)
    context.user_data.pop(CONFIRM, None)
    paste = await service(context).paste(update.effective_user.id, resolve_slug(context, ref))
    await show(update, ui.paste_view(paste, ref))


async def _title_of(update: Update, context: Ctx, ref: str) -> str | None:
    return (await service(context).paste(update.effective_user.id, resolve_slug(context, ref))).title


async def _edit_menu(update: Update, context: Ctx, ref: str) -> None:
    title = await _title_of(update, context, ref)
    context.user_data.pop(AWAIT, None)
    await show(update, ui.edit_menu(ref, title))


_INPUT_FIELDS = {"body": "paste content", "title": "title", "pw": "password"}
_IMMEDIATE_FIELDS = {
    "notitle": PasteFields(clear_title=True),
    "nopw": PasteFields(clear_password=True),
    "btn1": PasteFields(as_button=True),
    "btn0": PasteFields(as_button=False),
}


async def _edit_field(update: Update, context: Ctx, ref: str, field: str | None) -> None:
    if field in _INPUT_FIELDS:
        resolve_slug(context, ref)
        context.user_data[AWAIT] = {"kind": "edit", "ref": ref, "field": field}
        await show(update, ui.edit_input_prompt(ref, _INPUT_FIELDS[field]))
        return
    if field in _IMMEDIATE_FIELDS:
        await _apply_edit(update, context, ref, _IMMEDIATE_FIELDS[field])
        return
    raise Expired()


async def _apply_edit(update: Update, context: Ctx, ref: str, fields: PasteFields) -> None:
    try:
        paste = await service(context).update_paste(update.effective_user.id, resolve_slug(context, ref), fields)
    except (PasterLinkError, ServiceError) as exc:
        await show(update, error_screen(exc, back=ui.back_to_paste(ref)))
        return
    text, markup = ui.paste_view(paste, ref)
    await show(update, ("✅ Saved.\n\n" + text, markup))


async def _delete_ask(update: Update, context: Ctx, ref: str) -> None:
    title = await _title_of(update, context, ref)
    nonce = secrets.token_hex(4)
    context.user_data[CONFIRM] = {"ref": ref, "nonce": nonce}
    await show(update, ui.delete_confirm(ref, title, nonce))


async def _delete_confirmed(update: Update, context: Ctx, ref: str, nonce: str | None) -> None:
    # A delete runs only for the confirmation shown last, once. Stale or replayed "Yes" buttons are refused.
    pending = context.user_data.pop(CONFIRM, None)
    if not pending or pending["ref"] != ref or not nonce or not secrets.compare_digest(pending["nonce"], nonce):
        await show(update, ("⌛ This confirmation has expired. Nothing was deleted.", ui.back_to_paste(ref)))
        return
    try:
        await service(context).delete_paste(update.effective_user.id, resolve_slug(context, ref))
    except (PasterLinkError, ServiceError) as exc:
        await show(update, error_screen(exc, back=ui.back_to_paste(ref)))
        return
    await show(update, ui.deleted_screen())


# -- incoming messages --------------------------------------------------------------------


async def on_message(update: Update, context: Ctx) -> None:
    if not _is_private(update) or update.effective_user is None:
        return
    user_id = update.effective_user.id
    if not service(context).is_allowed(user_id):
        if looks_like_api_key(update.effective_message.text):
            await _delete_message_quietly(update)
        await show(update, ui.not_allowed_screen())
        return
    async with _lock(context, user_id):
        try:
            await _handle_message(update, context)
        except (PasterLinkError, ServiceError, UnsupportedContent) as exc:
            await show(update, error_screen(exc))
        except Expired:
            _reset(context)
            await show(update, ("⌛ That action has expired. Please start again.", ui.back_home()))
        except Exception:
            log.exception("message_failed tg_user=%s", user_id)
            await show(update, ("⚠️ Something went wrong. Please try again.", ui.back_home()))


async def _handle_message(update: Update, context: Ctx) -> None:
    message = update.effective_message
    awaiting = context.user_data.get(AWAIT)
    kind = awaiting["kind"] if awaiting else None

    if kind == "api_key":
        await _receive_api_key(update, context)
        return

    if kind == "draft_password" or (kind == "edit" and awaiting.get("field") == "pw"):
        # Passwords should not linger in the chat either.
        await _delete_message_quietly(update)

    if kind == "content":
        try:
            body = paste_body_from_message(message)
        except UnsupportedContent as exc:
            await show(update, (f"⚠️ {exc.user_message}", ui.cancel_only()))
            return
        new_draft = ui.Draft(idempotency_key=str(uuid.uuid4()), parts=[body])
        context.user_data[DRAFT] = new_draft
        context.user_data.pop(AWAIT, None)
        await show(update, ui.draft_screen(new_draft, note=_split_hint(body)))
        return

    if kind in {"draft_title", "draft_password"}:
        draft = _draft(context)
        try:
            if kind == "draft_title":
                draft.title = validate_title(message.text)
            else:
                draft.password = validate_password(message.text)
        except UnsupportedContent as exc:
            await show(update, (f"⚠️ {exc.user_message} Try again, or cancel.", ui.cancel_only()))
            return
        context.user_data.pop(AWAIT, None)
        await show(update, ui.draft_screen(draft))
        return

    if kind == "edit":
        ref = awaiting["ref"]
        field = awaiting["field"]
        try:
            if field == "body":
                fields = PasteFields(body=paste_body_from_message(message))
            elif field == "title":
                fields = PasteFields(title=validate_title(message.text))
            else:
                fields = PasteFields(password=validate_password(message.text))
        except UnsupportedContent as exc:
            await show(update, (f"⚠️ {exc.user_message} Try again, or cancel.", ui.edit_input_prompt(ref, _INPUT_FIELDS[field])[1]))
            return
        context.user_data.pop(AWAIT, None)
        await _apply_edit(update, context, ref, fields)
        return

    pending_draft: ui.Draft | None = context.user_data.get(DRAFT)
    if pending_draft is not None and message.text is not None:
        # Telegram splits long pastes into several messages; extra parts are appended, never dropped.
        pending_draft.parts.append(validate_body(message.text))
        await show(update, ui.draft_screen(pending_draft, note=f"➕ Added part {len(pending_draft.parts)} to the content."))
        return

    if looks_like_api_key(message.text):
        deleted = await _delete_message_quietly(update)
        note = "I deleted it from the chat." if deleted else "Please delete that message yourself."
        await show(update, (
            f"🔑 That looks like an API key. {note}\n\nTo connect, press 🔑 Connect PasterLink first, then send the key.",
            ui.back_home(),
        ))
        return

    await show(update, ("I wasn't expecting a message right now. Choose an option:", None))
    await show(update, ui.main_menu(service(context).connection(update.effective_user.id)))


def _split_hint(body: str) -> str | None:
    if len(body) >= 4000:
        return (
            "ℹ️ This message is close to Telegram's 4,096-character limit. If your text was longer, "
            "Telegram split it into several messages. Send the remaining parts now and they'll be added."
        )
    return None


# -- wiring --------------------------------------------------------------------------------


def register(application: Application, svc: BotService) -> None:
    application.bot_data[SERVICE_KEY] = svc
    private = filters.ChatType.PRIVATE
    application.add_handler(CommandHandler(["start", "menu"], start))
    application.add_handler(CommandHandler("help", help_command, filters=private))
    application.add_handler(CommandHandler("cancel", cancel, filters=private))
    application.add_handler(CallbackQueryHandler(on_callback))
    application.add_handler(MessageHandler(private & ~filters.COMMAND, on_message))
    application.add_error_handler(_on_error)


async def _on_error(update: object, context: Ctx) -> None:
    log.error("unhandled_update_error error=%s", type(context.error).__name__, exc_info=context.error)
