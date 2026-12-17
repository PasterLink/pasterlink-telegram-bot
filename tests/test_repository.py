"""Checks on the repository itself: public API only, safe examples, pinned dependencies."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = sorted((ROOT / "pasterlink_bot").glob("*.py"))
TEXT_FILES = [
    p for p in ROOT.rglob("*")
    if p.is_file()
    and not any(part in {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache", "data"} for part in p.parts)
    and p.suffix in {".py", ".md", ".toml", ".txt", ".yml", ".yaml", ".sh", ".example", ""}
]


def test_text_files_found():
    names = {p.name for p in TEXT_FILES}
    assert {"README.md", "Dockerfile", ".env.example", "app.py"} <= names


def test_only_the_public_api_is_used():
    # The bot reaches PasterLink only through the SDK, inside api.py.
    for path in SOURCE:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"^\s*(from|import) (httpx|requests|aiohttp|urllib\.request|http\.client)\b", text, re.M), path.name
        assert "/api/v1/" not in text, path.name
    imports_sdk = [p.name for p in SOURCE if re.search(r"^(from|import) pasterlink\b", p.read_text(), re.M)]
    assert "api.py" in imports_sdk


def test_env_example_has_no_secret_values():
    values = {}
    for line in (ROOT / ".env.example").read_text().splitlines():
        if line and not line.startswith("#"):
            name, _, value = line.partition("=")
            values[name] = value
    assert values["BOT_TOKEN"] == "" and values["BOT_ENCRYPTION_KEY"] == ""
    assert values["ALLOWED_TELEGRAM_USER_IDS"] == ""
    assert values["ALLOW_ALL_TELEGRAM_USERS"] == "false"  # the example is never public by default
    assert values["PASTERLINK_API_URL"] == "https://pasterlink.com/api/v1"
    for value in values.values():
        assert "plk_" not in value and not re.search(r"\d{5,}:", value)


def test_settings_and_env_example_agree():
    from pasterlink_bot import config

    documented = {line.partition("=")[0] for line in (ROOT / ".env.example").read_text().splitlines()
                  if line and not line.startswith("#")}
    read = set(re.findall(r'get\("([A-Z_]+)"\)', (ROOT / "pasterlink_bot" / "config.py").read_text()))
    assert documented == read
    assert config.DEFAULT_API_URL == "https://pasterlink.com/api/v1"


def test_secrets_and_data_are_ignored():
    gitignore = (ROOT / ".gitignore").read_text().splitlines()
    assert ".env" in gitignore and "!.env.example" in gitignore and "*.sqlite3" in gitignore
    dockerignore = (ROOT / ".dockerignore").read_text().splitlines()
    for entry in (".env", ".git", "tests", "data", "*.sqlite3"):
        assert entry in dockerignore, entry


def test_runtime_dependencies_are_pinned():
    lines = [l for l in (ROOT / "requirements.txt").read_text().splitlines() if l and not l.startswith("#")]
    assert {l.split("==")[0] for l in lines} == {"pasterlink", "python-telegram-bot", "cryptography"}
    assert all(re.fullmatch(r"[a-z-]+==[0-9.]+", l) for l in lines)


def test_workflow_actions_are_pinned_to_commits():
    for workflow in (ROOT / ".github" / "workflows").glob("*.yml"):
        for ref in re.findall(r"uses:\s*(\S+)", workflow.read_text()):
            assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", ref), ref
        assert "permissions:\n  contents: read" in workflow.read_text()


def test_docker_base_image_is_pinned_by_digest():
    assert re.search(r"^FROM python:3\.\d+-slim@sha256:[0-9a-f]{64}$", (ROOT / "Dockerfile").read_text(), re.M)


def test_license_and_brand():
    license_text = (ROOT / "LICENSE").read_text()
    assert license_text.startswith("MIT License") and "Copyright (c) 2026 PasterLink LLC" in license_text
    brand = (ROOT / "BRAND.md").read_text()
    assert "reserves all rights" in brand
    # Both official usernames are protected: the primary one and the earlier one.
    assert "@PasterLinkBot" in brand and "@PasterLink_bot" in brand
    assert (ROOT / "assets" / "brand" / "pasterlink-logo.svg").read_text().lstrip().startswith("<svg")


def test_readme_is_honest_about_scope():
    readme = (ROOT / "README.md").read_text()
    assert "not the official PasterLink bot" in readme
    # The primary official bot is linked first; the earlier username stays documented.
    assert "https://t.me/PasterLinkBot" in readme and "https://t.me/PasterLink_bot" in readme
    assert readme.index("@PasterLinkBot") < readme.index("@PasterLink_bot")
    assert "1,000 total" in readme and "Creator Mode" in readme
    assert "https://pasterlink.com/support" in (ROOT / "SECURITY.md").read_text()


def test_readme_documents_the_idempotency_window_and_its_limits():
    readme = (ROOT / "README.md").read_text()
    section = readme[readme.index("### Retrying a failed create"):readme.index("## Backups and key loss")]
    for phrase in ("60\nseconds", "After 60 seconds the protection ends", "Edits after a failure may be ignored",
                   "Only successful results are remembered", "The key lives only in the draft",
                   "The key doesn't lock", "not a guarantee", "*sent*"):
        assert phrase in section, phrase
    assert "is safe" not in section and "completely safe" not in section


def test_versions_agree():
    from pasterlink_bot import __version__

    assert f'version = "{__version__}"' in (ROOT / "pyproject.toml").read_text()


def test_docker_updates_are_limited_to_digest_and_patch():
    config = (ROOT / ".github" / "dependabot.yml").read_text()
    docker = config[config.index("package-ecosystem: docker"):]
    assert "dependency-name: python" in docker
    assert '"version-update:semver-major", "version-update:semver-minor"' in docker
