"""Business operations used by the Telegram handlers. Handlers never touch HTTP or SQL directly."""

from __future__ import annotations

import logging

from pasterlink import AuthenticationError, ConfigurationError, PermissionDeniedError

from .api import Api, Paste, PasteFields, PastePage, Profile
from .crypto import DecryptionError
from .storage import Connection, Storage

log = logging.getLogger(__name__)


class ServiceError(Exception):
    user_message = "Something went wrong."


class NotConnected(ServiceError):
    user_message = "Connect your PasterLink account first: open 🔑 Connect PasterLink."


class NotAllowed(ServiceError):
    user_message = "This bot is private. Ask its owner to add your Telegram account."


class CredentialUnavailable(ServiceError):
    user_message = (
        "Your stored API key could not be decrypted, so the bot can't use it. "
        "Disconnect and connect again."
    )


class InvalidApiKey(ServiceError):
    user_message = "That API key was not accepted by PasterLink. It may be wrong, expired or revoked."


class NotACreator(ServiceError):
    user_message = (
        "This key belongs to an account without Creator Mode. The PasterLink API is available to "
        "Creator Mode accounts, which unlock when their pastes reach 1,000 total views."
    )


class BotService:
    def __init__(self, storage: Storage, api: Api, *, allowed_user_ids: frozenset[int] | None):
        """allowed_user_ids=None means public mode; it must be chosen explicitly."""
        self.storage = storage
        self.api = api
        self.allowed_user_ids = allowed_user_ids

    def is_allowed(self, telegram_user_id: int) -> bool:
        return self.allowed_user_ids is None or telegram_user_id in self.allowed_user_ids

    def _check_allowed(self, telegram_user_id: int) -> None:
        if not self.is_allowed(telegram_user_id):
            raise NotAllowed()

    # -- account connection ---------------------------------------------------

    def connection(self, telegram_user_id: int) -> Connection:
        self.storage.ensure_user(telegram_user_id)
        return self.storage.get_connection(telegram_user_id)

    async def connect(self, telegram_user_id: int, api_key: str) -> Profile:
        """Verifies first; the key is stored (encrypted) only when PasterLink accepts it."""
        self._check_allowed(telegram_user_id)
        try:
            profile = await self.api.verify_api_key(api_key)
        except (AuthenticationError, ConfigurationError):
            log.info("connect_rejected tg_user=%s reason=unauthorized", telegram_user_id)
            raise InvalidApiKey() from None
        except PermissionDeniedError:
            # The API answers 403 to every request from an account without Creator Mode.
            log.info("connect_rejected tg_user=%s reason=not_creator", telegram_user_id)
            raise NotACreator() from None
        if not profile.is_creator:
            raise NotACreator()
        self.storage.save_connection(telegram_user_id, api_key, profile.id, profile.name, profile.is_creator)
        log.info("account_connected tg_user=%s pasterlink_user=%s", telegram_user_id, profile.id)
        return profile

    def disconnect(self, telegram_user_id: int) -> None:
        self.storage.clear_connection(telegram_user_id)
        log.info("account_disconnected tg_user=%s", telegram_user_id)

    def _api_key(self, telegram_user_id: int) -> str:
        self._check_allowed(telegram_user_id)
        try:
            key = self.storage.get_api_key(telegram_user_id)
        except DecryptionError:
            log.error("credential_decrypt_failed kind=api_key tg_user=%s", telegram_user_id)
            raise CredentialUnavailable() from None
        if key is None:
            raise NotConnected()
        return key

    # -- pastes (PasterLink is the source of truth) ------------------------------

    async def create_paste(self, telegram_user_id: int, fields: PasteFields, idempotency_key: str) -> Paste:
        paste = await self.api.create_paste(self._api_key(telegram_user_id), fields, idempotency_key)
        log.info("paste_created tg_user=%s slug=%s", telegram_user_id, paste.slug)
        return paste

    async def list_pastes(self, telegram_user_id: int, page: int) -> PastePage:
        return await self.api.list_pastes(self._api_key(telegram_user_id), page)

    async def paste(self, telegram_user_id: int, slug: str) -> Paste:
        return await self.api.get_paste(self._api_key(telegram_user_id), slug)

    async def update_paste(self, telegram_user_id: int, slug: str, fields: PasteFields) -> Paste:
        paste = await self.api.update_paste(self._api_key(telegram_user_id), slug, fields)
        log.info("paste_updated tg_user=%s slug=%s", telegram_user_id, slug)
        return paste

    async def delete_paste(self, telegram_user_id: int, slug: str) -> None:
        await self.api.delete_paste(self._api_key(telegram_user_id), slug)
        log.info("paste_deleted tg_user=%s slug=%s", telegram_user_id, slug)
