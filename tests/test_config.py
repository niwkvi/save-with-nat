"""Settings from the environment, and the clear messages for wrong ones."""

from __future__ import annotations

from pathlib import Path

import pytest

from save_bot.config import CLOUD_UPLOAD_LIMIT, LOCAL_UPLOAD_LIMIT, load_config

KEYS = (
    "BOT_TOKEN",
    "ALLOWED_USERS",
    "MAX_PARALLEL_JOBS",
    "COOKIES_FILE",
    "PROXY",
    "PROXY_FOR",
    "BOT_API_URL",
    "PORT",
    "WEBHOOK_URL",
    "RENDER_EXTERNAL_URL",
    "TAKE_OVER_WEBHOOK",
    "ADMIN_CHAT_ID",
    "THREADS_COOKIES_FILE",
    "YOUTUBE_COOKIES_FILE",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for key in KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("BOT_TOKEN", "123:abc")
    return monkeypatch


def test_defaults() -> None:
    config = load_config()
    assert config.max_parallel_jobs == 3
    assert not config.allowed_users
    assert config.cookies is config.proxy is config.port is config.admin_chat_id is None
    assert config.upload_limit == CLOUD_UPLOAD_LIMIT


def test_values(clean_env: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n")
    for key, value in {
        "ALLOWED_USERS": "7, 8",
        "MAX_PARALLEL_JOBS": "0",
        "COOKIES_FILE": str(cookies),
        "PROXY": "socks5h://127.0.0.1:1080",
        "PROXY_FOR": "TikTok, threads",
        "BOT_API_URL": "http://localhost:8081/",
        "PORT": "10000",
        "RENDER_EXTERNAL_URL": "https://save.example/",
        "ADMIN_CHAT_ID": "-100",
    }.items():
        clean_env.setenv(key, value)
    config = load_config()
    assert config.allowed_users == {7, 8}
    assert config.max_parallel_jobs == 1  # zero would hang every download
    assert config.cookies == cookies
    assert config.proxy_to("tiktok") == "socks5h://127.0.0.1:1080"
    assert config.proxy_to("instagram") is None
    assert config.bot_api_url == "http://localhost:8081"
    assert config.upload_limit == LOCAL_UPLOAD_LIMIT
    assert (config.port, config.webhook_url, config.admin_chat_id) == (10000, "https://save.example", -100)


@pytest.mark.parametrize(
    ("key", "value", "words"),
    [
        ("BOT_TOKEN", "", "BOT_TOKEN is not set"),
        ("ALLOWED_USERS", "nat", "numeric Telegram user ids"),
        ("MAX_PARALLEL_JOBS", "many", "MAX_PARALLEL_JOBS must be a whole number"),
        ("COOKIES_FILE", "/no/such/cookies.txt", "not a file"),
        ("THREADS_COOKIES_FILE", "/no/such/cookies.txt", "THREADS_COOKIES_FILE points to"),
        ("YOUTUBE_COOKIES_FILE", "/no/such/cookies.txt", "YOUTUBE_COOKIES_FILE points to"),
    ],
)
def test_wrong_settings_say_what_is_wrong(
    clean_env: pytest.MonkeyPatch, key: str, value: str, words: str
) -> None:
    clean_env.setenv(key, value)
    with pytest.raises(SystemExit, match=words):
        load_config()
