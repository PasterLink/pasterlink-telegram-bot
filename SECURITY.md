# Security policy

## Reporting a vulnerability

Please **do not** report security vulnerabilities in public GitHub issues,
discussions or pull requests.

Report them privately through **https://pasterlink.com/support**. Include:

- what is affected (this bot's code, the PasterLink API, or pasterlink.com);
- the version (see `pasterlink_bot/__init__.py`) and how you run it (Docker or Python);
- steps to reproduce, and the impact you expect;
- your contact details, if you would like us to follow up.

Please give us reasonable time to investigate and fix the issue before
disclosing it publicly. Do not access, modify or delete other people's data
while testing, and do not run tests that degrade the service (such as load or
denial-of-service tests).

This repository is the code only. Copies of the bot are run by the people who
host them: PasterLink cannot see or control a self-hosted bot. To report a bot
that impersonates PasterLink, use https://pasterlink.com/support.

## Secrets

- Never post a bot token, encryption key, API key or database in an issue,
  pull request, log, screenshot or commit. Use the mock keys in
  `tests/mock_server.py`.
- If an API key was exposed, revoke it in **Creator Dashboard → API Keys** on
  pasterlink.com. If a bot token was exposed, revoke it with `/revoke` in
  @BotFather.
- Keep `.env` and the database readable only by the account that runs the bot.

## What the bot protects

See [How it protects your API key](README.md#how-it-protects-your-api-key) in
the README. In short: keys are verified before storage, encrypted at rest,
deleted from the chat, never logged, and sent only to the PasterLink API over
HTTPS.

What it can't protect against: anyone with both the database and
`BOT_ENCRYPTION_KEY`, or with control of the server, can read the stored keys.
Run the bot on a machine you trust, and limit who can use it with
`ALLOWED_TELEGRAM_USER_IDS`.

## Supported versions

Security fixes go into the latest release only.
