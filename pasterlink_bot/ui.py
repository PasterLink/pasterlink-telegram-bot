"""Texts and inline keyboards. Pure functions: no I/O, easy to test.

All user-provided strings are HTML-escaped; messages use parse_mode=HTML.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import escape

from telegram import InlineKeyboardButton as Btn
from telegram import InlineKeyboardMarkup as Markup

from .api import Paste, PastePage
from .storage import Connection

Screen = tuple[str, Markup | None]

# Callback data (Telegram limit: 64 bytes)
HOME = "m:home"
CREATE = "m:create"
MINE = "m:mine"
CONNECT = "m:connect"
ACCOUNT = "m:account"
HELP = "m:help"
CANCEL = "x:cancel"
DISCONNECT = "acct:disc"

DRAFT_TITLE = "d:title"
DRAFT_PASSWORD = "d:pw"
DRAFT_NO_PASSWORD = "d:nopw"
DRAFT_TOGGLE_BUTTON = "d:btn"
DRAFT_CREATE = "d:go"

# Paste actions: "p:<action>:<ref>[:<extra>]"
PASTE = "p"
EDIT_FIELDS = ("body", "title", "notitle", "pw", "nopw", "btn1", "btn0")

CREATOR_MODE_NOTE = (
    "The PasterLink API is available to <b>Creator Mode</b> accounts. Creator Mode unlocks "
    "automatically when the pastes on your account reach <b>1,000 total views</b>."
)


@dataclass
class Draft:
    idempotency_key: str
    parts: list[str] = field(default_factory=list)
    title: str | None = None
    password: str | None = field(default=None, repr=False)
    as_button: bool = False
    # When the first Create attempt that may have created the paste anyway was *sent*
    # (not when it failed): PasterLink's 60-second window can start as soon as it arrives.
    ambiguous_since: float | None = None
    window_warning_shown: bool = False

    @property
    def body(self) -> str:
        return "\n".join(self.parts)

    def __repr__(self) -> str:
        return f"Draft(parts={len(self.parts)}, title={self.title!r}, password={'<set>' if self.password else None})"


def cb(*parts: object) -> str:
    data = ":".join(str(p) for p in parts)
    assert len(data.encode()) <= 64, "callback data too long"
    return data


def _date(value: datetime | str | None) -> str:
    if not value:
        return "unknown"
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return escape(str(value))
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc)
    return value.strftime("%Y-%m-%d %H:%M UTC")


def _label(title: str | None, fallback: str, limit: int = 40) -> str:
    text = (title or "").strip() or fallback
    return text if len(text) <= limit else text[: limit - 1] + "…"


def back_home() -> Markup:
    return Markup([[Btn("⬅️ Main menu", callback_data=HOME)]])


def cancel_only() -> Markup:
    return Markup([[Btn("✖️ Cancel", callback_data=CANCEL)]])


# -- main / help / account ------------------------------------------------------


def main_menu(conn: Connection) -> Screen:
    heading = "<b>PasterLink</b> · self-hosted bot\n\nCreate and manage your PasterLink pastes directly from Telegram."
    if conn.connected:
        status = f"🟢 Connected as <b>{escape(conn.pasterlink_name or 'your account')}</b>"
        rows = [
            [Btn("➕ Create Paste", callback_data=CREATE)],
            [Btn("📋 My Pastes", callback_data=MINE)],
            [Btn("👤 Account", callback_data=ACCOUNT), Btn("ℹ️ Help", callback_data=HELP)],
        ]
    else:
        status = f"🔑 Connect your PasterLink account with an API key to get started.\n\n{CREATOR_MODE_NOTE}"
        rows = [
            [Btn("🔑 Connect PasterLink", callback_data=CONNECT)],
            [Btn("👤 Account", callback_data=ACCOUNT), Btn("ℹ️ Help", callback_data=HELP)],
        ]
    return f"{heading}\n\n{status}", Markup(rows)


def not_allowed_screen() -> Screen:
    return "🔒 This PasterLink bot is private. Ask its owner to add your Telegram account.", None


def help_screen() -> Screen:
    text = (
        "<b>Help</b>\n\n"
        "This is a <b>self-hosted</b> PasterLink bot, run by its owner with the open-source "
        "pasterlink-telegram-bot project. It is not an official PasterLink bot "
        "(@PasterLinkBot or @PasterLink_bot).\n\n"
        "<b>Connect</b>: create an API key on PasterLink under Creator Dashboard → API Keys and send it "
        f"here. {CREATOR_MODE_NOTE}\n\n"
        "Then create, list, edit and delete the pastes in your account. "
        "Send paste content as a normal text message; files aren't supported.\n\n"
        "Commands: /start shows the menu, /cancel stops the current action."
    )
    return text, back_home()


def account_screen(conn: Connection) -> Screen:
    if conn.connected:
        text = (
            "<b>Account</b>\n\nStatus: <b>Connected</b>\n"
            f"Name: {escape(conn.pasterlink_name or 'unknown')}"
        )
        rows = [[Btn("🔌 Disconnect", callback_data=DISCONNECT)], [Btn("⬅️ Back", callback_data=HOME)]]
    else:
        text = "<b>Account</b>\n\nStatus: <b>Not connected</b>"
        rows = [[Btn("🔑 Connect PasterLink", callback_data=CONNECT)], [Btn("⬅️ Back", callback_data=HOME)]]
    return text, Markup(rows)


def connect_prompt() -> Screen:
    text = (
        "<b>Connect PasterLink</b>\n\n"
        "Create an API key on PasterLink under Creator Dashboard → API Keys, then send it here as a message.\n\n"
        f"{CREATOR_MODE_NOTE}\n\n"
        "The bot deletes your message right away and stores the key encrypted. "
        "It never asks for your email or password."
    )
    return text, cancel_only()


def disconnected_screen() -> Screen:
    text = (
        "🔌 <b>Disconnected.</b>\n\nThe bot has deleted your stored API key.\n\n"
        "This does <b>not</b> revoke the key on PasterLink. To revoke it, go to Creator Dashboard → API Keys."
    )
    return text, back_home()


def connected_screen(name: str | None) -> Screen:
    text = f"✅ <b>Connected</b> as {escape(name or 'your PasterLink account')}.\n\nNew pastes will belong to your account."
    return text, Markup([[Btn("➕ Create Paste", callback_data=CREATE)], [Btn("⬅️ Main menu", callback_data=HOME)]])


# -- create ---------------------------------------------------------------------


def content_prompt() -> Screen:
    return "<b>New paste</b>\n\nSend the paste content as a text message.", cancel_only()


def draft_screen(draft: Draft, note: str | None = None) -> Screen:
    chars = len(draft.body)
    lines = ["<b>📝 Draft ready</b>", ""]
    if note:
        lines += [note, ""]
    lines += [
        f"Characters: {chars:,}" + (f" ({len(draft.parts)} messages)" if len(draft.parts) > 1 else ""),
        f"Title: {escape(draft.title) if draft.title else '<i>none</i>'}",
        f"Password: {'set' if draft.password else '<i>none</i>'}",
        f"Links as buttons: {'On' if draft.as_button else 'Off'}",
        "",
        "Optional: set a title, password or button links, then press Create.",
        "<i>Sending another text message adds it to the content.</i>",
    ]
    password_btn = (
        Btn("🔓 Remove password", callback_data=DRAFT_NO_PASSWORD)
        if draft.password
        else Btn("🔒 Password", callback_data=DRAFT_PASSWORD)
    )
    rows = [
        [Btn("🏷 Title", callback_data=DRAFT_TITLE), password_btn],
        [Btn(f"🔘 Links as buttons: {'On' if draft.as_button else 'Off'}", callback_data=DRAFT_TOGGLE_BUTTON)],
        [Btn("✅ Create", callback_data=DRAFT_CREATE), Btn("✖️ Cancel", callback_data=CANCEL)],
    ]
    return "\n".join(lines), Markup(rows)


IDEMPOTENCY_WINDOW_NOTE = (
    "⏱ PasterLink may have created this paste anyway. If you press ✅ Create again <b>soon</b> (well "
    "within a minute), PasterLink normally returns the paste it already created instead of making a copy. "
    "This lowers the risk of a duplicate but <b>can't rule it out</b>, so if in doubt, check 📋 My Pastes "
    "first. If the first attempt did create the paste, changes you make to the draft now are not applied."
)

WINDOW_PASSED_NOTE = (
    "⚠️ About a minute has passed since the attempt that may have created this paste, so PasterLink can "
    "no longer recognise a retry and it could create a duplicate. Check 📋 My Pastes first. If the paste "
    "isn't there, press ✅ Create again."
)


def input_prompt(what: str) -> Screen:
    return f"Send the {what} as a text message.", cancel_only()


def created_screen(paste: Paste, ref: str) -> Screen:
    text = (
        "✅ <b>Paste created!</b>\n\n"
        f"Title: {escape(paste.title) if paste.title else '<i>none</i>'}\n"
        f"URL: {escape(paste.url)}"
    )
    rows = [
        [Btn("🔗 Open Paste", url=paste.url)],
        [Btn("✏️ Edit", callback_data=cb(PASTE, "e", ref)), Btn("🗑 Delete", callback_data=cb(PASTE, "d", ref))],
        [Btn("➕ Create Another", callback_data=CREATE)],
        [Btn("⬅️ Main menu", callback_data=HOME)],
    ]
    return text, Markup(rows)


# -- pastes ---------------------------------------------------------------------


def paste_list(page: PastePage, refs: list[str]) -> Screen:
    if page.total == 0:
        text = "<b>📋 My Pastes</b>\n\nYour PasterLink account has no pastes yet."
    else:
        text = f"<b>📋 My Pastes</b>\n\nYour PasterLink pastes ({page.total}). Page {page.current_page}/{page.last_page}."
    rows = [[Btn(_label(p.title, p.slug), callback_data=cb(PASTE, "v", ref))] for p, ref in zip(page.items, refs, strict=True)]
    rows.append(_pager(page.current_page, page.last_page))
    rows.append([Btn("➕ Create Paste", callback_data=CREATE)])
    rows.append([Btn("⬅️ Back", callback_data=HOME)])
    return text, Markup([r for r in rows if r])


def paste_view(paste: Paste, ref: str) -> Screen:
    lines = [
        f"<b>{escape(paste.title) if paste.title else '<i>Untitled</i>'}</b>",
        "",
        f"URL: {escape(paste.url)}",
        f"Created: {_date(paste.created_at)}",
        f"Views: {paste.seen_nbr:,}",
        f"Password: {'yes' if paste.password_protected else 'no'}",
        f"Links as buttons: {'On' if paste.as_button else 'Off'}",
    ]
    if paste.status and paste.status != "active":
        lines.append(f"Status: {escape(paste.status)}")
    rows = [
        [Btn("🔗 Open", url=paste.url)],
        [Btn("✏️ Edit", callback_data=cb(PASTE, "e", ref)), Btn("🗑 Delete", callback_data=cb(PASTE, "d", ref))],
        [Btn("⬅️ Back", callback_data=cb(PASTE, "l", 1))],
    ]
    return "\n".join(lines), Markup(rows)


# -- edit / delete --------------------------------------------------------------


def edit_menu(ref: str, title: str | None) -> Screen:
    text = f"<b>Edit</b> {escape(title) if title else '<i>Untitled</i>'}\n\nWhat do you want to change?"
    rows = [
        [Btn("📝 Replace content", callback_data=cb(PASTE, "ef", ref, "body"))],
        [Btn("🏷 Change title", callback_data=cb(PASTE, "ef", ref, "title")),
         Btn("🧹 Remove title", callback_data=cb(PASTE, "ef", ref, "notitle"))],
        [Btn("🔒 Set password", callback_data=cb(PASTE, "ef", ref, "pw")),
         Btn("🔓 Remove password", callback_data=cb(PASTE, "ef", ref, "nopw"))],
        [Btn("🔘 Buttons on", callback_data=cb(PASTE, "ef", ref, "btn1")),
         Btn("▫️ Buttons off", callback_data=cb(PASTE, "ef", ref, "btn0"))],
        [Btn("⬅️ Back", callback_data=cb(PASTE, "v", ref))],
    ]
    return text, Markup(rows)


def edit_input_prompt(ref: str, what: str) -> Screen:
    return f"Send the new {what} as a text message.", Markup([[Btn("✖️ Cancel", callback_data=cb(PASTE, "v", ref))]])


def delete_confirm(ref: str, title: str | None, nonce: str) -> Screen:
    text = (
        f"<b>Delete this paste?</b>\n\n{escape(title) if title else '<i>Untitled</i>'}\n\n"
        "This cannot be undone."
    )
    rows = [
        [Btn("🗑 Yes, Delete", callback_data=cb(PASTE, "dy", ref, nonce))],
        [Btn("Cancel", callback_data=cb(PASTE, "v", ref))],
    ]
    return text, Markup(rows)


def deleted_screen() -> Screen:
    return "🗑 <b>Paste deleted.</b>", Markup(
        [[Btn("📋 My Pastes", callback_data=MINE)], [Btn("⬅️ Main menu", callback_data=HOME)]]
    )


def back_to_paste(ref: str) -> Markup:
    return Markup([[Btn("⬅️ Back to paste", callback_data=cb(PASTE, "v", ref))], [Btn("⬅️ Main menu", callback_data=HOME)]])


def _pager(page: int, last_page: int) -> list[Btn]:
    row = []
    if page > 1:
        row.append(Btn("◀️ Prev", callback_data=cb(PASTE, "l", page - 1)))
    if page < last_page:
        row.append(Btn("Next ▶️", callback_data=cb(PASTE, "l", page + 1)))
    return row
