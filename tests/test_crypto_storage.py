import sqlite3

import pytest
from cryptography.fernet import Fernet

from pasterlink_bot.crypto import DecryptionError, SecretBox
from pasterlink_bot.storage import EncryptionKeyMismatch, Storage

from .conftest import API_KEY, USER_A, USER_B


def raw_rows(path: str, sql: str) -> list[tuple]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def test_encrypt_decrypt_round_trip(box):
    ciphertext = box.encrypt(API_KEY)
    assert ciphertext != API_KEY
    assert API_KEY not in ciphertext
    assert box.decrypt(ciphertext) == API_KEY


def test_encryption_is_randomized(box):
    assert box.encrypt(API_KEY) != box.encrypt(API_KEY)


def test_wrong_key_fails_closed(box):
    ciphertext = box.encrypt(API_KEY)
    with pytest.raises(DecryptionError):
        SecretBox(Fernet.generate_key().decode()).decrypt(ciphertext)


def test_tampered_ciphertext_is_rejected(box):
    ciphertext = box.encrypt(API_KEY)
    tampered = ciphertext[:-5] + ("A" if ciphertext[-5] != "A" else "B") + ciphertext[-4:]
    with pytest.raises(DecryptionError):
        box.decrypt(tampered)
    with pytest.raises(DecryptionError):
        box.decrypt("not-a-token")


def test_secret_box_repr_hides_key(key):
    assert key not in repr(SecretBox(key))


def test_schema_has_only_connection_tables(storage, db_path):
    assert storage.schema_version() == 1
    tables = {r[0] for r in raw_rows(db_path, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {"telegram_users", "meta", "schema_migrations"}


def test_migrations_are_idempotent(db_path, box):
    Storage(db_path, box).close()
    s = Storage(db_path, box)
    assert s.schema_version() == 1
    s.close()


def test_restart_with_a_different_key_refuses_to_start(db_path, box):
    Storage(db_path, box).close()
    with pytest.raises(EncryptionKeyMismatch):
        Storage(db_path, SecretBox(Fernet.generate_key().decode()))


def test_api_key_is_stored_encrypted(storage, db_path):
    storage.save_connection(USER_A, API_KEY, 42, "Alice", True)

    rows = raw_rows(db_path, "SELECT * FROM telegram_users")
    assert API_KEY not in repr(rows)
    assert storage.get_api_key(USER_A) == API_KEY
    conn = storage.get_connection(USER_A)
    assert conn.connected and conn.pasterlink_user_id == 42 and conn.pasterlink_name == "Alice"


def test_no_email_column_exists(db_path, storage):
    columns = {r[1] for r in raw_rows(db_path, "PRAGMA table_info(telegram_users)")}
    assert not any("email" in c for c in columns)


def test_database_file_never_contains_plaintext_secrets(storage, db_path):
    storage.save_connection(USER_A, API_KEY, 1, "A", True)
    storage.save_connection(USER_B, API_KEY[::-1], 2, "B", True)
    storage.close()
    for suffix in ("", "-wal"):
        try:
            content = open(db_path + suffix, "rb").read()
        except FileNotFoundError:
            continue
        assert API_KEY.encode() not in content
        assert API_KEY[::-1].encode() not in content


def test_connections_are_isolated_by_telegram_user(storage):
    storage.save_connection(USER_A, API_KEY, 1, "A", True)
    assert storage.get_api_key(USER_B) is None
    assert not storage.get_connection(USER_B).connected
    storage.clear_connection(USER_B)
    assert storage.get_api_key(USER_A) == API_KEY


def test_clearing_the_connection_removes_key_and_metadata(storage):
    storage.save_connection(USER_A, API_KEY, 1, "A", True)
    storage.clear_connection(USER_A)
    conn = storage.get_connection(USER_A)
    assert not conn.connected and conn.pasterlink_name is None and conn.pasterlink_user_id is None
    assert storage.get_api_key(USER_A) is None


def test_reconnecting_replaces_the_key(storage):
    storage.save_connection(USER_A, API_KEY, 1, "A", True)
    storage.save_connection(USER_A, API_KEY[::-1], 1, "A", True)
    assert storage.get_api_key(USER_A) == API_KEY[::-1]


def test_database_file_is_private(storage, db_path):
    import os
    import stat

    mode = stat.S_IMODE(os.stat(db_path).st_mode)
    assert mode & 0o077 == 0, oct(mode)
