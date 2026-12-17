"""Commands, links and the global error handler."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import Counter
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from aiogram import Bot, F, Router
from aiogram.enums import ChatAction
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.types import ErrorEvent, FSInputFile, Message, ReplyParameters

from . import fetch, ui
from .config import Config
from .links import Link, Unsupported, find_link

logger = logging.getLogger(__name__)

PER_USER = 3  # links one person can have in progress at once


class Jobs:
    """Downloads in progress: a cap for the whole bot, and one per person so nobody crowds out the rest."""

    def __init__(self, parallel: int) -> None:
        self.slots = asyncio.Semaphore(parallel)
        self.per_user: Counter[int] = Counter()


def build_router() -> Router:
    """A new router for each dispatcher: aiogram attaches a router to one dispatcher only."""
    router = Router(name="main")
    router.message.register(cmd_start, CommandStart())
    router.message.register(cmd_help, Command("help"))
    router.message.register(on_text, F.text | F.caption)
    # stickers, voice notes and the like: say what the bot can do instead of staying silent
    router.message.register(fallback)
    return router


async def cmd_start(message: Message) -> None:
    await message.answer(ui.WELCOME)


async def cmd_help(message: Message) -> None:
    await message.answer(ui.HELP)


async def on_text(message: Message, bot: Bot, config: Config, jobs: Jobs) -> None:
    try:
        link = find_link(message.text or message.caption or "")
    except Unsupported:
        await message.reply(ui.NOT_YET)
        return
    if not link:
        await message.answer(ui.NO_LINK)
        return
    user_id = message.from_user.id
    if jobs.per_user[user_id] >= PER_USER:
        await message.reply(ui.BUSY)
        return
    jobs.per_user[user_id] += 1
    try:
        await save(message, bot, link, config, jobs)
    finally:
        jobs.per_user[user_id] -= 1
        if not jobs.per_user[user_id]:
            del jobs.per_user[user_id]


async def save(message: Message, bot: Bot, link: Link, config: Config, jobs: Jobs) -> None:
    original = ui.original_kb(link.url)
    reply = ReplyParameters(message_id=message.message_id, allow_sending_without_reply=True)
    typing = asyncio.create_task(keep_uploading(bot, message.chat.id))
    try:
        with TemporaryDirectory(prefix="save-bot-") as temp:
            try:
                async with jobs.slots:
                    video = await fetch.fetch_video(
                        link, Path(temp), config.upload_limit, config.cookies, config.proxy
                    )
            except fetch.NoVideo:
                await message.reply(ui.NO_VIDEO, reply_markup=original)
                return
            except fetch.TooLarge:
                await message.reply(ui.TOO_LARGE, reply_markup=original)
                return
            except fetch.FetchError:
                await message.reply(ui.FAILED, reply_markup=original)
                return
            try:
                await message.answer_video(
                    FSInputFile(video.path, filename=f"{link.platform}.mp4"),
                    width=video.width,
                    height=video.height,
                    duration=video.duration,
                    supports_streaming=True,
                    reply_markup=original,
                    reply_parameters=reply,
                )
            except TelegramAPIError as exc:
                logger.warning("Telegram refused the video for %s: %s", link.url, exc)
                await message.reply(ui.NOT_SENT, reply_markup=original)
    finally:
        typing.cancel()


async def keep_uploading(bot: Bot, chat_id: int) -> None:
    """Telegram shows "sending video" for five seconds at a time, so it is renewed until the video is in."""
    with contextlib.suppress(TelegramAPIError):
        while True:
            await bot.send_chat_action(chat_id, ChatAction.UPLOAD_VIDEO)
            await asyncio.sleep(4)


async def fallback(message: Message) -> None:
    await message.answer(ui.NO_LINK)


async def on_error(event: ErrorEvent, bot: Bot, admin_chat_id: int | None = None) -> None:
    """Log unexpected failures, tell the user instead of leaving them waiting, and the admin if set."""
    update, exc = event.update, event.exception
    user_id = update.message.from_user.id if update.message and update.message.from_user else None
    logger.error("Failed to handle update %s from user %s", update.update_id, user_id, exc_info=exc)
    if update.message:
        with contextlib.suppress(TelegramAPIError):
            await bot.send_message(update.message.chat.id, ui.ERROR)
    if admin_chat_id:
        details = escape(f"{type(exc).__name__}: {exc}"[:500])
        text = f"⚠️ Error for user <code>{user_id}</code>, update {update.update_id}\n<code>{details}</code>"
        with contextlib.suppress(TelegramAPIError):
            await bot.send_message(admin_chat_id, text)
