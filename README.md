<p align="center">
  <a href="https://pasterlink.com"><img src="assets/brand/pasterlink-logo.svg" alt="PasterLink" height="72"></a>
</p>

<h1 align="center">pasterlink-telegram-bot</h1>

<p align="center">
  A self-hostable Telegram bot for managing your PasterLink pastes through the public Creator API.
</p>

<p align="center">
  <a href="https://github.com/PasterLink/pasterlink-telegram-bot/actions/workflows/ci.yml"><img src="https://github.com/PasterLink/pasterlink-telegram-bot/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT License"></a>
  <a href="https://pypi.org/project/pasterlink/"><img src="https://img.shields.io/pypi/v/pasterlink?label=built%20on%20pasterlink" alt="Built on the pasterlink package"></a>
</p>

> [!IMPORTANT]
> **This is not the official PasterLink bot.** The official bot is
> [@PasterLinkBot](https://t.me/PasterLinkBot), run by PasterLink. Its earlier
> username [@PasterLink_bot](https://t.me/PasterLink_bot) is also official and
> still works. This repository is open-source code that **you** run on your own
> server, with your own Telegram bot. Whoever hosts a copy is responsible for it.

## What it does

Connect your PasterLink account with an API key, then from a private Telegram chat:

- **Create** pastes from text messages, with an optional title, password and
  "links as buttons". Long texts that Telegram splits into several messages are
  joined, never truncated.
- **List** your pastes, page by page.
- **View** a paste's link, views, and settings.
- **Edit** the content, title, password and button setting.
- **Delete** pastes, always after a confirmation.

The bot talks to PasterLink only through the public
[PasterLink API v1](https://github.com/PasterLink/pasterlink-api), using the
official [`pasterlink`](https://pypi.org/project/pasterlink/) Python package.
It uses no private endpoints and needs no special access from PasterLink.

## Requirements: Creator Mode

The PasterLink API is available to **Creator Mode** accounts only. Creator Mode
unlocks automatically when the pastes on your account reach **1,000 total
views**. You can follow your progress in the Creator Dashboard on
pasterlink.com.

Until then, PasterLink refuses API keys from your account, and this bot can't
connect it. It tells you so instead of storing the key. In the meantime, use
[pasterlink.com](https://pasterlink.com) or the official
[@PasterLinkBot](https://t.me/PasterLinkBot).

To run the bot you also need:

- a Telegram bot token from [@BotFather](https://t.me/BotFather);
- Docker, or Python 3.11 or newer;
- a server or computer that stays on. The bot uses long polling, so it needs no
  public URL, open port or TLS certificate.

## Quick start with Docker

1. **Create your bot.** In Telegram, open @BotFather, send `/newbot`, and pick
   a name and username of your own (see [Naming your bot](#naming-your-bot)).
   Copy the token it gives you.

2. **Configure it.**

   ```sh
   git clone https://github.com/PasterLink/pasterlink-telegram-bot.git
   cd pasterlink-telegram-bot
   cp .env.example .env
   chmod 600 .env
   ```

   Edit `.env`: set `BOT_TOKEN`, and set `BOT_ENCRYPTION_KEY` to a new key:

   ```sh
   docker run --rm python:3.13-slim sh -c \
     "pip -q install cryptography && python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'"
   ```

   Then decide who may use the bot. **The bot refuses to start until you do.**
   Set `ALLOWED_TELEGRAM_USER_IDS` to your numeric Telegram user id, plus those
   of anyone else you trust. To find your id, set the variable to `0` for the
   first start, send `/start` to your bot, and look for
   `access_denied tg_user=<id>` in the logs. Then put that id in `.env` and
   restart. To open the bot to everyone, see [Access](#access).

3. **Start it.**

   ```sh
   docker compose up -d --build
   docker compose logs -f
   ```

   Open your bot in Telegram, send `/start`, and press **🔑 Connect PasterLink**.
   Create an API key on pasterlink.com under **Creator Dashboard → API Keys** and
   send it to the bot. The bot deletes your message right away.

Without Compose:

```sh
docker build -t pasterlink-telegram-bot .
docker volume create pasterlink-bot-data
docker run -d --name pasterlink-bot --restart unless-stopped \
  --env-file .env -v pasterlink-bot-data:/data pasterlink-telegram-bot
```

## Running without Docker

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt

mkdir -p data && chmod 700 data
cp .env.example .env && chmod 600 .env
# In .env, also set:  DATABASE_PATH=./data/bot.sqlite3  and  HEALTH_FILE=./data/bot.health

set -a; . ./.env; set +a
python -m pasterlink_bot
```

The bot doesn't read `.env` itself: it reads environment variables. The
`set -a` line loads the file into your shell for this run. Stop the bot with
Ctrl+C. For a long-running setup, use Docker or a process manager such as
systemd.

## Configuration

All settings are environment variables. The bot checks them all at startup and
lists every problem at once, without printing secret values.

| Variable | Required | Default | Description |
|---|---|---|---|
| `BOT_TOKEN` | yes | | Telegram bot token from @BotFather. |
| `BOT_ENCRYPTION_KEY` | yes | | Fernet key that encrypts the stored API keys. [Back it up](#backups-and-key-loss). |
| `ALLOWED_TELEGRAM_USER_IDS` | one of these two | | Comma-separated Telegram user ids allowed to use the bot. |
| `ALLOW_ALL_TELEGRAM_USERS` | one of these two | `false` | `true` lets anyone use the bot. Can't be combined with the list above. |
| `PASTERLINK_API_URL` | no | `https://pasterlink.com/api/v1` | API root. HTTPS only (plain HTTP only for `localhost`). |
| `LOG_LEVEL` | no | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`. |
| `DATABASE_PATH` | no | `/data/bot.sqlite3` | SQLite database file. Its directory must exist and be writable. |
| `HEALTH_FILE` | no | `/tmp/pasterlink-bot.health` | Heartbeat file used by the Docker health check. |

### Access

The bot is private by default. It refuses to start unless you either list the
allowed users in `ALLOWED_TELEGRAM_USER_IDS`, or explicitly set
`ALLOW_ALL_TELEGRAM_USERS=true`. Anyone else gets a short "this bot is private"
reply and nothing is sent to PasterLink.

In public mode, anyone who finds your bot can connect **their own** PasterLink
account to it. They can never see other users' keys or pastes, but your server
would be storing their encrypted keys, and you would be responsible for that.
The bot logs a warning at every start in public mode.

## How it protects your API key

- **Encrypted at rest.** Keys are encrypted with Fernet (AES-128-CBC with
  HMAC-SHA256) using `BOT_ENCRYPTION_KEY`, and the database file is created
  owner-only. The database never holds a plaintext key, your email address or
  paste content.
- **Verified before saving.** A key is stored only after PasterLink accepts it
  and confirms that the account has Creator Mode.
- **Removed from the chat.** The message that contains your key is deleted at
  once. If Telegram doesn't allow it, the bot asks you to delete it. Password
  messages are deleted the same way. A key pasted at any other moment is deleted
  too.
- **Never logged.** Logs contain events, status codes and Telegram user ids,
  never keys, tokens, passwords or paste content. As a second line of defence, a
  redacting formatter removes anything that looks like a key or token.
- **Sent only to PasterLink.** The `pasterlink` package sends the key only in the
  `Authorization` header, only over HTTPS, and never follows redirects.
- **Confirmations.** Deletes need a confirmation button that works once, only
  for that paste, and expires on restart.
- **No automatic create retries.** If creating a paste fails in a way that
  leaves it unclear whether it was created (a timeout, a dropped connection or a
  server error), the bot does **not** retry on its own. It keeps your draft and
  lets you decide. See [Retrying a failed create](#retrying-a-failed-create).
  Only a rate-limit response, which PasterLink sends before doing anything, is
  retried automatically. Duplicate button presses are ignored.
- **Private chats only.** The bot ignores group chats.
- **Disconnect** deletes the stored key. It does not revoke the key on
  PasterLink: revoke it in Creator Dashboard → API Keys.

The Docker image runs as an unprivileged user (uid 10001). The entrypoint starts
as root only to fix the ownership of the `/data` volume. The example
`docker-compose.yml` also uses a read-only root filesystem and drops all other
capabilities.

### Retrying a failed create

Every draft gets its own idempotency key, sent with each Create attempt for that
draft. PasterLink remembers the result of a successful create for **60
seconds**. If the same key arrives again within that time, it returns the paste
it already created instead of making a new one.

So after an unclear failure, pressing ✅ Create again soon **lowers the risk** of
a duplicate: you normally get either the paste that was already created, or a
new one if the first attempt never got through. It is **not a guarantee**. The
bot says so in the chat, and suggests checking 📋 My Pastes when in doubt. Know
the limits:

- **After 60 seconds the protection ends.** A retry can then create a
  duplicate. The bot counts from the moment the first uncertain attempt was
  *sent*, not from when it failed (which can be up to 15 seconds later). It
  stops relying on the window after 50 seconds, and warns you once before
  sending. Check 📋 My Pastes, and press Create again only if the paste isn't
  there.
- **Only successful results are remembered.** The window starts when PasterLink
  finishes the first request. If that request is still running when the retry
  arrives, or failed partway through, PasterLink has nothing to return yet, and
  the retry may be handled as a new paste.
- **The key doesn't lock.** Two requests with the same key at the same moment
  could both create a paste. The bot never sends two at once for the same user,
  but a slow first request can still be running on PasterLink's side when you
  retry.
- **Edits after a failure may be ignored.** If the first attempt did create the
  paste, a retry returns that paste as it was first sent, without your later
  changes to the title, password, settings or content. Edit the paste afterwards
  instead.
- **The key lives only in the draft.** Cancelling the draft, starting a new
  one, or restarting the bot discards it. Sending the same text again later is a
  new paste with a new key, so check 📋 My Pastes first.

## Backups and key loss

The bot keeps one SQLite database (`/data/bot.sqlite3` in Docker). Pastes are
stored on PasterLink, not in it. It holds only the encrypted API keys of
connected users.

- **Back up `BOT_ENCRYPTION_KEY`** somewhere safe, separate from the database
  backup. A database backup is useless without the key, and the key alone
  reveals nothing.
- **If you lose the key** or change it, the bot refuses to start, so that keys
  can't be silently corrupted. To recover, move the old database aside and
  start again with a new key. Each user then connects again. No pastes are lost.
- **If the database or key may have leaked,** revoke the affected API keys on
  pasterlink.com and set up the bot with a new key and an empty database.

To back up the Docker volume:

```sh
docker compose stop
docker run --rm -v pasterlink-telegram-bot_bot-data:/data -v "$PWD":/backup \
  python:3.13-slim sh -c "cp /data/bot.sqlite3 /backup/bot-backup.sqlite3"
docker compose start
```

Compose prefixes volume names with the project name: check yours with
`docker volume ls`.

## Naming your bot

Give your bot your own name and username in @BotFather. Do not present it as
official or use the PasterLink logo as its profile picture. "My paste bot (works
with PasterLink)" is fine, while "PasterLink" or "PasterLink Official" is not.
See [BRAND.md](BRAND.md).

## Health checks and operations

- The Docker image has a `HEALTHCHECK`. The bot refreshes a heartbeat file every
  30 seconds while polling works and Telegram answers. A stuck or disconnected
  bot turns unhealthy within about 2.5 minutes.
- `docker stop` (SIGTERM) shuts the bot down gracefully.
- Exit codes: `2` invalid configuration, `3` wrong `BOT_ENCRYPTION_KEY` for the
  database, `4` Telegram rejected the bot token.
- PasterLink allows 60 API requests per minute per key. If you hit the limit,
  the bot waits a few seconds once, then tells you when to try again.

## Architecture

```
Telegram ──long polling──▶ handlers.py ──▶ service.py ──▶ api.py ──▶ pasterlink (SDK) ──HTTPS──▶ PasterLink API v1
                              │  ui.py          │
                              │  content.py     └──▶ storage.py (SQLite, keys encrypted by crypto.py)
```

| Module | Role |
|---|---|
| `app.py` | Startup: configuration, logging, storage, polling, graceful shutdown. |
| `config.py` | Reads and validates environment variables. |
| `handlers.py` | Telegram conversation: a small state machine, per-user locks, confirmations. |
| `ui.py` | Texts and inline keyboards (pure functions, HTML-escaped). |
| `content.py` | Validates paste content, titles and passwords. |
| `service.py` | Business rules: connect and disconnect, paste operations, access list. |
| `api.py` | Wraps the synchronous `pasterlink` SDK for asyncio and maps errors to safe messages. |
| `storage.py`, `crypto.py` | SQLite storage and Fernet encryption of API keys. |
| `logging_setup.py`, `health.py` | Redacting logs and the Docker heartbeat. |

Pastes are never cached: every list, view and edit asks PasterLink, so the bot
always shows what is really on your account.

## Development

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest
mypy
```

The tests drive the real handlers with simulated Telegram updates, through the
real `pasterlink` package, against a local mock of the PasterLink API
(`tests/mock_server.py`). They never contact Telegram or pasterlink.com and need
no keys.

To try the bot by hand against the mock, run `python tests/mock_server.py --port 8787`.
Then start the bot with `PASTERLINK_API_URL=http://127.0.0.1:8787/api/v1` and a
test bot token, and connect with the key `test-creator-key`.

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## Related

- [PasterLink API documentation](https://github.com/PasterLink/pasterlink-api): reference, OpenAPI description and examples.
- [pasterlink on PyPI](https://pypi.org/project/pasterlink/) ([source](https://github.com/PasterLink/pasterlink-python)): the official Python client this bot is built on.

## License

The code is released under the [MIT License](LICENSE). Copyright © 2026
PasterLink LLC.

The PasterLink name and logo are **not** covered by the MIT License. PasterLink
LLC reserves all rights in them. See [BRAND.md](BRAND.md).
