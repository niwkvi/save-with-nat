"""Messages through the real dispatcher, with Telegram and the download replaced by stand-ins."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from aiogram import Bot
from aiogram.methods import SendChatAction, SendMessage, SendVideo
from aiogram.types import Update

from save_bot import build_dispatcher, fetch, handlers, ui
from save_bot.config import Config

TOKEN = "123456:TEST-token"
NAT, STRANGER = 7, 8
REEL = "https://www.instagram.com/reel/Example123/"


def config(**overrides) -> Config:
    values = {
        "bot_token": TOKEN,
        "allowed_users": frozenset(),
        "max_parallel_jobs": 2,
        "cookies": None,
        "proxy": None,
        "bot_api_url": None,
        "port": None,
        "webhook_url": None,
        "take_over_webhook": False,
        "admin_chat_id": None,
    }
    return Config(**(values | overrides))


def message(text: str, user: int = NAT, chat_type: str = "private", update_id: int = 1) -> Update:
    chat_id = user if chat_type == "private" else -100
    return Update.model_validate(
        {
            "update_id": update_id,
            "message": {
                "message_id": 10 + update_id,
                "date": 0,
                "text": text,
                "chat": {"id": chat_id, "type": chat_type},
                "from": {"id": user, "is_bot": False, "first_name": "Nat"},
            },
        }
    )


async def deliver(updates: list[Update], fake_fetch, cfg: Config | None = None) -> list:
    """Feed updates one after another and return every call the bot made to Telegram."""
    dp = build_dispatcher(cfg or config())
    async with Bot(TOKEN) as bot:
        with (
            patch.object(Bot, "__call__", new_callable=AsyncMock) as telegram,
            patch.object(fetch, "fetch_video", side_effect=fake_fetch),
        ):
            await asyncio.gather(*(dp.feed_update(bot, update) for update in updates))
            return [c.args[0] for c in telegram.await_args_list if not isinstance(c.args[0], SendChatAction)]


async def sample(link, directory: Path, max_bytes, cookies=None, proxy=None) -> fetch.Video:
    path = directory / "video.mp4"
    path.write_bytes(b"video")
    sample.paths.append(path)
    return fetch.Video(path, 720, 1280, 12)


@pytest.fixture(autouse=True)
def fresh_samples():
    sample.paths = []


def texts(calls: list) -> list[str]:
    return [c.text for c in calls if isinstance(c, SendMessage)]


def test_a_reel_comes_back_as_a_video_and_nothing_is_left_on_disk() -> None:
    calls = asyncio.run(deliver([message("look " + REEL + "?igsh=abc")], sample))
    [video] = calls
    assert isinstance(video, SendVideo)
    assert (video.width, video.height, video.duration, video.supports_streaming) == (720, 1280, 12, True)
    assert video.reply_parameters.message_id == 11
    assert video.reply_markup.inline_keyboard[0][0].url == REEL
    assert not sample.paths[0].exists()


def test_tiktok_short_link() -> None:
    calls = asyncio.run(deliver([message("https://vm.tiktok.com/ZMabc123/")], sample))
    assert isinstance(calls[0], SendVideo)
    assert calls[0].video.filename == "tiktok.mp4"


@pytest.mark.parametrize(
    ("error", "text"),
    [(fetch.FetchError, ui.FAILED), (fetch.TooLarge, ui.TOO_LARGE), (fetch.NoVideo, ui.NO_VIDEO)],
)
def test_failures_explain_and_offer_the_original(error: type[Exception], text: str) -> None:
    calls = asyncio.run(deliver([message(REEL)], AsyncMock(side_effect=error("x"))))
    [answer] = calls
    assert answer.text == text
    assert answer.reply_markup.inline_keyboard[0][0].url == REEL


def test_texts_without_a_saveable_link() -> None:
    updates = [
        message("hello", update_id=1),
        message("https://www.tiktok.com/@nat/photo/123", update_id=2),
        message("/start", update_id=3),
    ]
    calls = asyncio.run(deliver(updates, sample))
    assert sorted(texts(calls)) == sorted([ui.NO_LINK, ui.NOT_YET, ui.WELCOME])
    assert not sample.paths


def test_group_chats_are_ignored() -> None:
    assert asyncio.run(deliver([message(REEL, chat_type="group")], sample)) == []


def test_allowed_users_keep_the_bot_private() -> None:
    cfg = config(allowed_users=frozenset({NAT}))
    calls = asyncio.run(
        deliver([message(REEL, user=STRANGER, update_id=1), message(REEL, update_id=2)], sample, cfg)
    )
    assert texts(calls) == [ui.PRIVATE]
    assert len(sample.paths) == 1
    assert sum(isinstance(c, SendVideo) for c in calls) == 1


def test_one_person_cannot_queue_endless_links() -> None:
    release = asyncio.Event()

    async def slow(*args, **kwargs):
        await release.wait()
        return await sample(*args, **kwargs)

    async def scenario() -> list:
        updates = [message(REEL, update_id=i) for i in range(1, handlers.PER_USER + 2)]
        task = asyncio.create_task(deliver(updates, slow))
        await asyncio.sleep(0.05)
        release.set()
        return await task

    calls = asyncio.run(scenario())
    assert texts(calls) == [ui.BUSY]
    assert sum(isinstance(c, SendVideo) for c in calls) == handlers.PER_USER


def test_unexpected_errors_reach_the_user_and_the_admin() -> None:
    calls = asyncio.run(
        deliver([message(REEL)], AsyncMock(side_effect=RuntimeError("boom")), config(admin_chat_id=99))
    )
    assert calls[0].text == ui.ERROR
    assert calls[1].chat_id == 99
    assert "RuntimeError: boom" in calls[1].text
