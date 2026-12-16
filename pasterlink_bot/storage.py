"""Bot-local SQLite storage for connected accounts. API keys are stored encrypted.

Pastes themselves are never stored here: PasterLink is the source of truth.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from .crypto import DecryptionError, SecretBox

_KEY_CHECK_NAME = "encryption_key_check"
_KEY_CHECK_VALUE = "pasterlink-bot-key-check-v1"

MIGRATIONS: list[str] = [
    # 1: initial schema
    """
    CREATE TABLE telegram_users (
        telegram_user_id     INTEGER PRIMARY KEY,
        encrypted_api_key    TEXT NULL,
        pasterlink_user_id   INTEGER NULL,
        pasterlink_name      TEXT NULL,
        pasterlink_is_creator INTEGER NULL,
        connected_at         TEXT NULL,
        created_at           TEXT NOT NULL,
        updated_at           TEXT NOT NULL
    );

    CREATE TABLE meta (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """,
]


class EncryptionKeyMismatch(Exception):
    """The database was written with a different BOT_ENCRYPTION_KEY."""


@dataclass(frozen=True)
class Connection:
    telegram_user_id: int
    pasterlink_user_id: int | None
    pasterlink_name: str | None
    is_creator: bool
    connected: bool


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Storage:
    def __init__(self, path: str, box: SecretBox):
        self._box = box
        if path != ":memory:" and not os.path.exists(path):
            # Create the file owner-only before SQLite opens it (it holds encrypted credentials).
            os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
        self._db = sqlite3.connect(path, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.execute("PRAGMA busy_timeout = 5000")
        if path != ":memory:":
            self._db.execute("PRAGMA journal_mode = WAL")
        self._migrate()
        self._check_encryption_key()

    def close(self) -> None:
        self._db.close()

    # -- schema -------------------------------------------------------------

    def _migrate(self) -> None:
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        current = self._db.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]
        for version, sql in enumerate(MIGRATIONS, start=1):
            if version <= current:
                continue
            self._db.execute("BEGIN IMMEDIATE")
            try:
                for statement in filter(str.strip, sql.split(";")):
                    self._db.execute(statement)
                self._db.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)", (version, _now()))
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise

    def schema_version(self) -> int:
        return self._db.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]

    def _check_encryption_key(self) -> None:
        # Refuse to run with a different key rather than silently failing on every stored secret.
        row = self._db.execute("SELECT value FROM meta WHERE key = ?", (_KEY_CHECK_NAME,)).fetchone()
        if row is None:
            self._db.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?)", (_KEY_CHECK_NAME, self._box.encrypt(_KEY_CHECK_VALUE))
            )
            return
        try:
            ok = self._box.decrypt(row["value"]) == _KEY_CHECK_VALUE
        except DecryptionError:
            ok = False
        if not ok:
            raise EncryptionKeyMismatch(
                "BOT_ENCRYPTION_KEY does not match the key this database was created with. "
                "Restore the original key; stored API keys cannot be recovered without it."
            )

    # -- users / connections ------------------------------------------------

    def ensure_user(self, telegram_user_id: int) -> None:
        now = _now()
        self._db.execute(
            "INSERT INTO telegram_users (telegram_user_id, created_at, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT (telegram_user_id) DO NOTHING",
            (telegram_user_id, now, now),
        )

    def get_connection(self, telegram_user_id: int) -> Connection:
        row = self._db.execute(
            "SELECT * FROM telegram_users WHERE telegram_user_id = ?", (telegram_user_id,)
        ).fetchone()
        if row is None:
            return Connection(telegram_user_id, None, None, False, False)
        return Connection(
            telegram_user_id=telegram_user_id,
            pasterlink_user_id=row["pasterlink_user_id"],
            pasterlink_name=row["pasterlink_name"],
            is_creator=bool(row["pasterlink_is_creator"]),
            connected=row["encrypted_api_key"] is not None,
        )

    def save_connection(
        self, telegram_user_id: int, api_key: str, pasterlink_user_id: int | None, name: str | None, is_creator: bool
    ) -> None:
        self.ensure_user(telegram_user_id)
        now = _now()
        self._db.execute(
            "UPDATE telegram_users SET encrypted_api_key = ?, pasterlink_user_id = ?, pasterlink_name = ?, "
            "pasterlink_is_creator = ?, connected_at = ?, updated_at = ? WHERE telegram_user_id = ?",
            (self._box.encrypt(api_key), pasterlink_user_id, name, int(is_creator), now, now, telegram_user_id),
        )

    def get_api_key(self, telegram_user_id: int) -> str | None:
        """Raises DecryptionError if the stored key cannot be decrypted."""
        row = self._db.execute(
            "SELECT encrypted_api_key FROM telegram_users WHERE telegram_user_id = ?", (telegram_user_id,)
        ).fetchone()
        if row is None or row["encrypted_api_key"] is None:
            return None
        return self._box.decrypt(row["encrypted_api_key"])

    def clear_connection(self, telegram_user_id: int) -> None:
        self._db.execute(
            "UPDATE telegram_users SET encrypted_api_key = NULL, pasterlink_user_id = NULL, pasterlink_name = NULL, "
            "pasterlink_is_creator = NULL, connected_at = NULL, updated_at = ? WHERE telegram_user_id = ?",
            (_now(), telegram_user_id),
        )
