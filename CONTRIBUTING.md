# Contributing

Thanks for helping improve pasterlink-telegram-bot.

## What belongs here

- Bug fixes, and improvements to the conversation flows, security and docs.
- Better tests.

The bot uses only the public [PasterLink API](https://github.com/PasterLink/pasterlink-api),
through the [`pasterlink`](https://github.com/PasterLink/pasterlink-python)
package, and cannot add features to it. Please open an issue before starting
something large. Feature requests for the API itself are welcome through
https://pasterlink.com/support.

## Ground rules

- **Never commit a secret**: no bot tokens, API keys, encryption keys or
  databases. Tests use the mock keys in `tests/mock_server.py`.
- **Never log secrets or content.** Log events and ids, not keys, passwords or
  paste text. `tests/test_logging_health.py` checks this, so extend it when you
  add a flow.
- **API access goes through `pasterlink_bot/api.py`** and the `pasterlink`
  package only.
- **Keep it small.** Prefer a simple, obvious change over a new abstraction or
  dependency.
- Add tests for any change in behaviour.

## Development setup

Requirements: Python 3.11+.

```sh
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt

pytest   # flows, API adapter, storage, config, logging, against a local mock
mypy     # type checking
```

The tests never contact Telegram or pasterlink.com and need no keys.

## Pull requests

1. Fork the repository and create a branch.
2. Make your change and run the checks above.
3. Add an entry under **Unreleased** in [CHANGELOG.md](CHANGELOG.md).
4. Open a pull request that explains what changed and why.

By contributing, you agree that your contributions are licensed under the
repository's [MIT License](LICENSE).
