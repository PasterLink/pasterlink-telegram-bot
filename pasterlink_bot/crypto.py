"""Authenticated encryption at rest for stored API keys (Fernet: AES-CBC + HMAC-SHA256)."""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken


class DecryptionError(Exception):
    """A stored value could not be decrypted: wrong BOT_ENCRYPTION_KEY or tampered data."""


class SecretBox:
    def __init__(self, key: str):
        self._fernet = Fernet(key.encode())

    def __repr__(self) -> str:
        return "SecretBox(<redacted>)"

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, ciphertext: str) -> str:
        try:
            return self._fernet.decrypt(ciphertext.encode()).decode()
        except (InvalidToken, ValueError, TypeError) as exc:
            raise DecryptionError("Stored value cannot be decrypted with the configured key.") from exc
