"""Settings loaded from the environment or a .env file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

# search from the working directory: an installed package lives far from the project's .env
load_dotenv(find_dotenv(usecwd=True))

# Telegram's cloud Bot API takes uploads up to 50 MB; a local Bot API server takes up to 2000 MB
CLOUD_UPLOAD_LIMIT = 50 * 1024 * 1024
LOCAL_UPLOAD_LIMIT = 2000 * 1024 * 1024


@dataclass(frozen=True)
class Config:
    bot_token: str
    allowed_users: frozenset[int]  # empty: anyone can use the bot
    max_parallel_jobs: int
    cookies: Path | None  # a cookies.txt export, for posts Instagram shows only to a signed-in visitor
    proxy: str | None  # where a platform is blocked or limits the server's IP
    proxy_for: frozenset[str]  # the platforms that go through it
    bot_api_url: str | None  # a local Bot API server, which lifts the upload limit
    port: int | None  # set by hosts like Render: with webhook_url, the webhook listens on it
    webhook_url: str | None  # public address: with it the bot takes updates by webhook instead of polling
    take_over_webhook: bool  # let polling clear a webhook that is set, e.g. when moving off a host
    admin_chat_id: int | None  # where unexpected errors are reported, if set
    # a cookies.txt export from threads.com, for posts Threads shows only to a signed-in visitor
    threads_cookies: Path | None = None
    # a cookies.txt export from youtube.com: YouTube asks servers to sign in before it shows a video
    youtube_cookies: Path | None = None

    def proxy_to(self, platform: str) -> str | None:
        return self.proxy if platform in self.proxy_for else None

    @property
    def upload_limit(self) -> int:
        return LOCAL_UPLOAD_LIMIT if self.bot_api_url else CLOUD_UPLOAD_LIMIT


def user_ids(raw: str) -> frozenset[int]:
    try:
        return frozenset(int(part) for part in raw.replace(",", " ").split())
    except ValueError:
        raise SystemExit("ALLOWED_USERS must be numeric Telegram user ids, separated by commas.") from None


def number(name: str, default: int | None = None) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise SystemExit(f"{name} must be a whole number, not {raw!r}.") from None


def cookie_file(name: str) -> Path | None:
    raw = os.getenv(name, "").strip()
    if raw and not Path(raw).is_file():
        raise SystemExit(f"{name} points to {raw}, which is not a file.")
    return Path(raw) if raw else None


def load_config() -> Config:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("BOT_TOKEN is not set. Put it in .env or the environment.")
    cookies, threads_cookies = cookie_file("COOKIES_FILE"), cookie_file("THREADS_COOKIES_FILE")
    youtube_cookies = cookie_file("YOUTUBE_COOKIES_FILE")
    # Render sets RENDER_EXTERNAL_URL itself, so there the webhook needs no extra setting
    webhook = os.getenv("WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL") or ""
    return Config(
        bot_token=token,
        allowed_users=user_ids(os.getenv("ALLOWED_USERS", "")),
        # zero would leave the download semaphore with no slots and hang every request
        max_parallel_jobs=max(1, number("MAX_PARALLEL_JOBS", 3)),
        cookies=cookies,
        proxy=os.getenv("PROXY", "").strip() or None,
        # an account signed in from one country and used from another looks stolen, so Instagram
        # can stay direct while TikTok goes through the proxy
        proxy_for=frozenset(
            os.getenv("PROXY_FOR", "instagram,tiktok,threads,youtube").replace(",", " ").lower().split()
        ),
        bot_api_url=os.getenv("BOT_API_URL", "").strip().rstrip("/") or None,
        port=number("PORT"),
        webhook_url=webhook.strip().rstrip("/") or None,
        take_over_webhook=os.getenv("TAKE_OVER_WEBHOOK", "").strip().lower() in ("1", "true", "yes"),
        admin_chat_id=number("ADMIN_CHAT_ID"),
        threads_cookies=threads_cookies,
        youtube_cookies=youtube_cookies,
    )
