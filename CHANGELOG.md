# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- First public version of the self-hostable bot.
- Connect a PasterLink Creator account with an API key. The key is verified,
  encrypted at rest and deleted from the chat.
- Create, list, view, edit and delete pastes through the public PasterLink API
  v1, using the official `pasterlink` Python package.
- Private by default: the bot starts only with an access list
  (`ALLOWED_TELEGRAM_USER_IDS`) or an explicit public-mode opt-in
  (`ALLOW_ALL_TELEGRAM_USERS=true`).
- Paste creation is never retried automatically after an ambiguous failure.
  Retrying is left to the user and reuses the same idempotency key. The bot
  explains PasterLink's 60-second idempotency window and its limits, counts it
  from when the first uncertain attempt was sent, and warns before a retry that
  falls outside it.
- Docker image running as a non-root user, with a health check, plus an example
  `docker-compose.yml`.
