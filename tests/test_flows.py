"""End-to-end conversations: real handlers -> service -> pasterlink SDK -> local mock API."""

import sqlite3

import pytest
from pasterlink import APITimeoutError, ServerError

from pasterlink_bot import ui
from pasterlink_bot.api import Api
from pasterlink_bot.service import BotService

from .conftest import (
    CREATOR,
    LIMITED,
    REGULAR,
    USER_A,
    USER_B,
    RecordingApi,
    TelegramUser,
    add_paste,
    connect,
    mock_pastes,
)


async def create(user: TelegramUser, body: str = "hello world") -> None:
    await user.press(ui.CREATE)
    await user.send(body)
    await user.press(ui.DRAFT_CREATE)


def only_paste() -> dict:
    pastes = mock_pastes()
    assert len(pastes) == 1, pastes.keys()
    return next(iter(pastes.values()))


# -- main menu / access ---------------------------------------------------------------------


async def test_start_for_a_new_user_asks_to_connect_and_explains_creator_mode(user_a, api):
    await user_a.start()
    text = user_a.last_text
    assert "Create and manage your PasterLink pastes directly from Telegram." in text
    assert "self-hosted" in text
    assert "1,000 total views" in text and "Creator Mode" in text
    assert set(user_a.buttons()) == {"🔑 Connect PasterLink", "👤 Account", "ℹ️ Help"}
    assert not api.calls


async def test_start_when_connected_shows_paste_actions(user_a):
    await connect(user_a)
    await user_a.start()
    assert "Connected as <b>Test Creator</b>" in user_a.last_text
    assert set(user_a.buttons()) == {"➕ Create Paste", "📋 My Pastes", "👤 Account", "ℹ️ Help"}


async def test_help_distinguishes_from_the_official_bot(user_a):
    await user_a.help()
    assert "not an official PasterLink bot (@PasterLinkBot or @PasterLink_bot)" in user_a.last_text
    assert "1,000 total views" in user_a.last_text


async def test_group_chats_are_refused(bot_data, api):
    user = TelegramUser(USER_A, bot_data, chat_type="group")
    await user.start()
    assert "private chat" in user.last_text
    await user.press(ui.CREATE)
    assert "private chat" in (user.answers[-1] or "")
    assert not api.calls


async def test_create_without_a_connection_leads_to_connect(user_a, api):
    await user_a.press(ui.CREATE)
    assert "Connect PasterLink" in user_a.last_text
    await user_a.send(CREATOR)  # the next message is treated as the key and deleted
    assert user_a.deleted_messages == [CREATOR]
    assert "Connected" in user_a.last_text
    assert api.calls == ["verify_api_key"]


async def test_my_pastes_without_a_connection_explains(user_a, api):
    await user_a.press(ui.MINE)
    assert "Connect your PasterLink account first" in user_a.last_text
    assert not api.calls


async def test_allowlist_blocks_other_telegram_users(storage, api):
    svc = BotService(storage, api, allowed_user_ids=frozenset({USER_A}))
    bot_data = {"service": svc}
    allowed, stranger = TelegramUser(USER_A, bot_data), TelegramUser(USER_B, bot_data)

    await stranger.start()
    assert "private" in stranger.last_text and stranger.buttons() == {}
    await stranger.press(ui.CONNECT)
    assert "private" in (stranger.answers[-1] or "")
    key = "plk_live_" + "s" * 40
    await stranger.send(key)
    assert stranger.deleted_messages == [key]  # a key sent to a closed bot is still removed
    await stranger.help()
    assert "private" in stranger.last_text
    assert not api.calls
    assert storage.get_api_key(USER_B) is None

    await connect(allowed)
    assert "Connected" in allowed.last_text


# -- connect / account --------------------------------------------------------------------


async def test_connect_verifies_deletes_message_and_stores_encrypted(user_a, storage, db_path):
    await connect(user_a)

    assert user_a.deleted_messages == [CREATOR]
    assert "Connected" in user_a.last_text and "Test Creator" in user_a.last_text
    assert CREATOR not in user_a.all_text()
    conn = storage.get_connection(USER_A)
    assert conn.connected and conn.pasterlink_user_id == 1 and conn.pasterlink_name == "Test Creator"
    raw = sqlite3.connect(db_path).execute("SELECT * FROM telegram_users").fetchall()
    assert CREATOR not in repr(raw) and "creator@example.com" not in repr(raw)


async def test_invalid_api_key_is_not_stored(user_a, storage):
    bad = "plk_live_" + "x" * 40
    await user_a.press(ui.CONNECT)
    await user_a.send(bad)
    assert user_a.deleted_messages == [bad]
    assert "not accepted" in user_a.last_text
    assert bad not in user_a.all_text()
    assert storage.get_api_key(USER_A) is None


async def test_key_shaped_garbage_is_refused_without_a_request(user_a, api, storage):
    await user_a.press(ui.CONNECT)
    await user_a.send("two words")
    assert "doesn't look like a PasterLink API key" in user_a.last_text
    assert user_a.deleted_messages == ["two words"]
    assert not api.calls and storage.get_api_key(USER_A) is None


async def test_account_without_creator_mode_is_not_stored(user_a, storage):
    await user_a.press(ui.CONNECT)
    await user_a.send(REGULAR)
    assert "Creator Mode" in user_a.last_text and "1,000 total views" in user_a.last_text
    assert storage.get_api_key(USER_A) is None


async def test_connect_when_pasterlink_is_unreachable(user_a, storage, sleeps):
    user_a.bot_data["service"].api = RecordingApi("http://127.0.0.1:9/api/v1", sleeps)  # nothing listens on port 9
    await user_a.press(ui.CONNECT)
    await user_a.send(CREATOR)
    assert "could not be reached" in user_a.last_text
    assert storage.get_api_key(USER_A) is None


async def test_undeletable_key_message_warns_the_user(user_a):
    await user_a.press(ui.CONNECT)
    await user_a.send(CREATOR, delete_fails=True)
    assert "couldn't delete your message" in user_a.last_text


async def test_stray_api_key_is_deleted_even_outside_the_connect_flow(user_a, api, storage):
    key = "plk_live_" + "z" * 40
    await user_a.send(key)
    assert user_a.deleted_messages == [key]
    assert "looks like an API key" in user_a.last_text
    assert not api.calls and storage.get_api_key(USER_A) is None


async def test_account_screen_disconnected_and_connected(user_a):
    await user_a.press(ui.ACCOUNT)
    assert "Status: <b>Not connected</b>" in user_a.last_text
    assert set(user_a.buttons()) == {"🔑 Connect PasterLink", "⬅️ Back"}

    await connect(user_a)
    await user_a.press(ui.ACCOUNT)
    assert "Status: <b>Connected</b>" in user_a.last_text and "Name: Test Creator" in user_a.last_text
    assert set(user_a.buttons()) == {"🔌 Disconnect", "⬅️ Back"}


async def test_disconnect_removes_key_and_metadata(user_a, storage, api):
    await connect(user_a)
    await user_a.press(ui.DISCONNECT)
    assert "does <b>not</b> revoke the key on PasterLink" in user_a.last_text
    conn = storage.get_connection(USER_A)
    assert not conn.connected and conn.pasterlink_name is None and conn.pasterlink_user_id is None
    assert storage.get_api_key(USER_A) is None
    calls = len(api.calls)
    await user_a.press(ui.MINE)
    assert "Connect your PasterLink account first" in user_a.last_text
    assert len(api.calls) == calls


async def test_each_telegram_user_uses_only_their_own_key(user_a, user_b, storage):
    await connect(user_a)
    assert storage.get_api_key(USER_B) is None
    await user_b.press(ui.MINE)
    assert "Connect your PasterLink account first" in user_b.last_text


# -- create -----------------------------------------------------------------------------------


async def test_create_happy_path(user_a):
    await connect(user_a)
    await user_a.press(ui.CREATE)
    assert "New paste" in user_a.last_text
    await create(user_a, "hello world")

    paste = only_paste()
    assert paste["title"] is None and paste["password"] is None and not paste["as_button"]
    assert "Paste created!" in user_a.last_text
    url = user_a.buttons()["🔗 Open Paste"]
    assert url.endswith("/paste/" + paste["slug"])
    assert {"✏️ Edit", "🗑 Delete", "➕ Create Another"} <= set(user_a.buttons())


async def test_create_with_optional_settings(user_a):
    await connect(user_a)
    await user_a.press(ui.CREATE)
    await user_a.send("content")
    await user_a.press(ui.DRAFT_TITLE)
    await user_a.send("My title")
    await user_a.press(ui.DRAFT_PASSWORD)
    await user_a.send("s3cret-pass")
    await user_a.press(ui.DRAFT_TOGGLE_BUTTON)
    assert "Password: set" in user_a.last_text and "s3cret-pass" not in user_a.all_text()
    await user_a.press(ui.DRAFT_CREATE)

    paste = only_paste()
    assert paste["title"] == "My title" and paste["password"] == "s3cret-pass" and paste["as_button"]
    assert "s3cret-pass" in user_a.deleted_messages  # password message removed from the chat


async def test_draft_password_can_be_removed(user_a):
    await connect(user_a)
    await user_a.press(ui.CREATE)
    await user_a.send("content")
    await user_a.press(ui.DRAFT_PASSWORD)
    await user_a.send("pw-123")
    await user_a.press(ui.DRAFT_NO_PASSWORD)
    await user_a.press(ui.DRAFT_CREATE)
    assert only_paste()["password"] is None


async def test_create_can_be_cancelled_and_sends_nothing(user_a, api):
    await connect(user_a)
    await user_a.press(ui.CREATE)
    await user_a.send("content")
    await user_a.press(ui.CANCEL)
    await user_a.press(ui.DRAFT_CREATE)
    assert "expired" in user_a.last_text
    assert "create_paste" not in api.calls and not mock_pastes()


async def test_cancel_command_clears_the_draft(user_a, api):
    await connect(user_a)
    await user_a.press(ui.CREATE)
    await user_a.send("content")
    await user_a.cancel()
    assert any(text == "Cancelled." for text, _ in user_a.outputs)
    await user_a.press(ui.DRAFT_CREATE)
    assert "expired" in user_a.last_text and not mock_pastes()


async def test_double_create_press_makes_one_paste(user_a):
    await connect(user_a)
    await create(user_a)
    await user_a.press(ui.DRAFT_CREATE)
    assert "expired" in user_a.last_text
    assert len(mock_pastes()) == 1


async def test_concurrent_duplicate_press_is_ignored(user_a, api):
    from pasterlink_bot import handlers

    lock = handlers._lock(user_a._context(), USER_A)
    await lock.acquire()
    try:
        await user_a.press(ui.DRAFT_CREATE)
    finally:
        lock.release()
    assert user_a.answers[-1] == "Still working on your previous request…"
    assert not api.calls


async def test_non_text_content_is_rejected(user_a):
    await connect(user_a)
    await user_a.press(ui.CREATE)
    await user_a.send(None, document=object())
    assert "Files aren't supported yet" in user_a.last_text
    await user_a.send(None)
    assert "text message" in user_a.last_text
    assert not mock_pastes()


async def test_extra_messages_are_appended_not_dropped(user_a):
    await connect(user_a)
    await user_a.press(ui.CREATE)
    await user_a.send("x" * 4096)
    assert "4,096" in user_a.last_text
    await user_a.send("second part")
    assert "Added part 2" in user_a.last_text
    await user_a.press(ui.DRAFT_CREATE)
    assert "second part" in only_paste()["body"]


async def test_retry_after_an_ambiguous_failure_reuses_the_idempotency_key(user_a, monkeypatch):
    await connect(user_a)
    api = user_a.bot_data["service"].api
    real_create = Api.create_paste
    keys: list[str] = []

    async def flaky(self, api_key, fields, idempotency_key):
        keys.append(idempotency_key)
        paste = await real_create(self, api_key, fields, idempotency_key)
        if len(keys) == 1:
            raise APITimeoutError("The request timed out.")  # created, but the answer was lost
        return paste

    monkeypatch.setattr(Api, "create_paste", flaky)
    await user_a.press(ui.CREATE)
    await user_a.send("content")
    await user_a.press(ui.DRAFT_CREATE)
    assert "did not answer in time" in user_a.last_text and "Draft ready" in user_a.last_text
    await user_a.press(ui.DRAFT_CREATE)

    assert len(keys) == 2 and keys[0] == keys[1] and len(keys[0]) == 36
    assert "Paste created!" in user_a.last_text
    assert len(mock_pastes()) == 1  # PasterLink returned the original paste, no duplicate
    assert api is user_a.bot_data["service"].api


async def test_server_error_keeps_the_draft(user_a, monkeypatch):
    await connect(user_a)

    async def down(self, *args, **kwargs):
        raise ServerError("Server error.", status_code=503)

    monkeypatch.setattr(Api, "create_paste", down)
    await create(user_a)
    assert "having trouble" in user_a.last_text and "Draft ready" in user_a.last_text


async def test_validation_errors_show_field_messages(user_a):
    await connect(user_a)
    await user_a.press(ui.CREATE)
    await user_a.send("content")
    await user_a.press(ui.DRAFT_TITLE)
    await user_a.send("t" * 255)
    # The bot accepts 255 characters; make the mock reject the paste instead.
    draft = user_a.user_data["draft"]
    draft.parts = ["   "]
    await user_a.press(ui.DRAFT_CREATE)
    assert "did not accept" in user_a.last_text and "•" in user_a.last_text


async def test_rate_limit_is_waited_out_when_short(bot_data, sleeps):
    user = TelegramUser(USER_A, bot_data)
    await connect(user, LIMITED)
    # The mock rate-limits the first two requests with Retry-After: 1. The SDK retries once.
    assert sleeps == [1.0]
    assert "Connected" not in user.last_text and "too often" in user.last_text
    await user.press(ui.CONNECT)
    await user.send(LIMITED)
    assert "Connected" in user.last_text


# -- list / view ------------------------------------------------------------------------------------


async def test_my_pastes_lists_and_pages(user_a):
    await connect(user_a)
    for i in range(30):
        add_paste(title=f"Paste {i:02d}")
    await user_a.press(ui.MINE)
    assert "(30)" in user_a.last_text and "Page 1/2" in user_a.last_text
    buttons = user_a.buttons()
    assert "Next ▶️" in buttons and "◀️ Prev" not in buttons
    assert len([b for b in buttons if b.startswith("Paste ")]) == 25
    await user_a.press(buttons["Next ▶️"])
    assert "Page 2/2" in user_a.last_text and "◀️ Prev" in user_a.buttons()


async def test_empty_list(user_a):
    await connect(user_a)
    await user_a.press(ui.MINE)
    assert "no pastes yet" in user_a.last_text


async def test_view_shows_details(user_a):
    await connect(user_a)
    slug = add_paste(title="Shown <b>safely</b>")
    await user_a.press(ui.MINE)
    await user_a.press(user_a.button("Shown"))
    text = user_a.last_text
    assert "Shown &lt;b&gt;safely&lt;/b&gt;" in text
    assert f"/paste/{slug}" in text and "Views: 0" in text and "Password: no" in text


async def test_other_accounts_pastes_are_not_found(user_a):
    await connect(user_a)
    await user_a.press(ui.cb("p", "v", "otherUs1"))
    assert "not found" in user_a.last_text


async def test_long_slugs_use_expiring_refs(user_a, bot_data):
    await connect(user_a)
    slug = "a-very-long-custom-slug-that-does-not-fit-in-callback-data-at-all"
    add_paste(title="Long", slug=slug)
    await user_a.press(ui.MINE)
    data = user_a.buttons()["Long"]
    assert len(data.encode()) <= 64 and slug not in data
    await user_a.press(data)
    assert slug in user_a.last_text

    restarted = TelegramUser(USER_A, bot_data)
    await restarted.press(data)
    assert "expired" in restarted.last_text


# -- edit ----------------------------------------------------------------------------------------------


async def test_edit_title_body_password_and_buttons(user_a):
    await connect(user_a)
    slug = add_paste(title="Old")

    await user_a.press(ui.cb("p", "e", slug))
    assert "Edit" in user_a.last_text and "Old" in user_a.last_text
    await user_a.press(ui.cb("p", "ef", slug, "title"))
    await user_a.send("New")
    assert "✅ Saved." in user_a.last_text and mock_pastes()[slug]["title"] == "New"

    await user_a.press(ui.cb("p", "ef", slug, "body"))
    await user_a.send("new body")
    assert "new body" in mock_pastes()[slug]["body"]

    await user_a.press(ui.cb("p", "ef", slug, "pw"))
    await user_a.send("pw-456")
    assert mock_pastes()[slug]["password"] == "pw-456"
    assert "pw-456" in user_a.deleted_messages and "pw-456" not in user_a.all_text()

    await user_a.press(ui.cb("p", "ef", slug, "btn1"))
    assert mock_pastes()[slug]["as_button"]
    await user_a.press(ui.cb("p", "ef", slug, "btn0"))
    assert not mock_pastes()[slug]["as_button"]


async def test_edit_can_clear_title_and_password(user_a):
    await connect(user_a)
    slug = add_paste(title="Has title")
    mock_pastes()[slug]["password"] = "old"
    await user_a.press(ui.cb("p", "ef", slug, "notitle"))
    await user_a.press(ui.cb("p", "ef", slug, "nopw"))
    assert mock_pastes()[slug]["title"] is None and mock_pastes()[slug]["password"] is None
    assert "Untitled" in user_a.last_text and "Password: no" in user_a.last_text


async def test_invalid_edit_input_asks_again(user_a, api):
    await connect(user_a)
    slug = add_paste(title="Keep")
    await user_a.press(ui.cb("p", "ef", slug, "title"))
    await user_a.send("line one\nline two")
    assert "single line" in user_a.last_text
    assert mock_pastes()[slug]["title"] == "Keep" and "update_paste" not in api.calls


async def test_editing_another_accounts_paste_is_refused(user_a):
    await connect(user_a)
    await user_a.press(ui.cb("p", "ef", "otherUs1", "btn1"))
    assert "refused" in user_a.last_text
    assert user_a.buttons()["⬅️ Back to paste"] == ui.cb("p", "v", "otherUs1")


# -- delete -------------------------------------------------------------------------------------------


async def test_delete_requires_confirmation(user_a):
    await connect(user_a)
    slug = add_paste(title="Bye")
    await user_a.press(ui.cb("p", "d", slug))
    assert "Delete this paste?" in user_a.last_text and "cannot be undone" in user_a.last_text
    assert slug in mock_pastes()
    await user_a.press(user_a.button("🗑 Yes"))
    assert "Paste deleted." in user_a.last_text and slug not in mock_pastes()


async def test_delete_cancel_sends_nothing(user_a, api):
    await connect(user_a)
    slug = add_paste()
    await user_a.press(ui.cb("p", "d", slug))
    await user_a.press(user_a.button("Cancel"))
    assert slug in mock_pastes() and "delete_paste" not in api.calls


async def test_delete_confirmation_cannot_be_replayed_or_forged(user_a, api):
    await connect(user_a)
    slug = add_paste()

    # No confirmation was shown: a hand-made "yes" does nothing.
    await user_a.press(ui.cb("p", "dy", slug, "deadbeef"))
    assert "expired" in user_a.last_text and "delete_paste" not in api.calls

    await user_a.press(ui.cb("p", "d", slug))
    yes = user_a.button("🗑 Yes")
    await user_a.press(ui.cb("p", "dy", slug, "00000000"))
    assert "expired" in user_a.last_text
    await user_a.press(yes)  # the wrong guess consumed the confirmation
    assert "delete_paste" not in api.calls

    await user_a.press(ui.cb("p", "d", slug))
    yes = user_a.button("🗑 Yes")
    await user_a.press(yes)
    await user_a.press(yes)
    assert api.calls.count("delete_paste") == 1 and slug not in mock_pastes()


async def test_confirmation_for_one_paste_cannot_delete_another(user_a, api):
    await connect(user_a)
    first, second = add_paste(), add_paste()
    await user_a.press(ui.cb("p", "d", first))
    nonce = user_a.button("🗑 Yes").rsplit(":", 1)[1]
    await user_a.press(ui.cb("p", "dy", second, nonce))
    assert "expired" in user_a.last_text
    assert {first, second} <= set(mock_pastes()) and "delete_paste" not in api.calls


async def test_confirmation_is_lost_after_restart(user_a, bot_data, api):
    await connect(user_a)
    slug = add_paste(title="Persisted")
    await user_a.press(ui.cb("p", "d", slug))
    yes = user_a.button("🗑 Yes")

    restarted = TelegramUser(USER_A, bot_data)  # empty user_data, like after a restart
    await restarted.press(yes)
    assert "expired" in restarted.last_text and slug in mock_pastes()

    # Short slugs are in the button itself, so view buttons keep working after a restart.
    await restarted.press(ui.cb("p", "v", slug))
    assert "Persisted" in restarted.last_text


async def test_revoked_key_is_explained_and_kept_until_the_user_disconnects(user_a, storage):
    await connect(user_a)
    storage.save_connection(USER_A, "plk_live_revoked" + "r" * 20, 1, "Test Creator", True)
    await user_a.press(ui.MINE)
    assert "rejected your saved API key" in user_a.last_text
    assert "👤 Account" in user_a.buttons()
    assert storage.get_connection(USER_A).connected


async def test_undecryptable_key_fails_safely(user_a, storage, db_path):
    await connect(user_a)
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE telegram_users SET encrypted_api_key = 'garbage' WHERE telegram_user_id = ?", (USER_A,))
    conn.commit()
    conn.close()
    await user_a.press(ui.MINE)
    assert "could not be decrypted" in user_a.last_text


# -- stale state ---------------------------------------------------------------------------------


@pytest.mark.parametrize("data", ["zzz", "p:l:notanumber", "p:l:0", "p:zz:abc", "p:ef:abc:nope", "p:v:~deadbeef",
                                  "g:v:1", "a:v:abc", ""])
async def test_unknown_and_malformed_callbacks_are_expired(user_a, api, data):
    await user_a.press(data)
    assert "expired" in user_a.last_text
    assert not api.calls


async def test_unexpected_message_shows_menu(user_a, api):
    await user_a.send("hello?")
    assert "wasn't expecting" in user_a.all_text()
    assert "Create and manage your PasterLink pastes" in user_a.last_text
    assert not api.calls


async def test_text_after_restart_mid_conversation_is_not_sent_anywhere(user_a, bot_data):
    await connect(user_a)
    await user_a.press(ui.CREATE)
    restarted = TelegramUser(USER_A, bot_data)
    await restarted.send("my paste content")
    assert "wasn't expecting" in restarted.all_text()
    assert not mock_pastes()
