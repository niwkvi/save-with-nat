"""Commands, links and the global error handler."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import Counter, OrderedDict
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from aiogram import Bot, F, Router
from aiogram.enums import ChatAction
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    ErrorEvent,
    FSInputFile,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    InputMediaVideo,
    Message,
    ReplyParameters,
)

from . import fetch, sources, ui
from .config import Config
from .links import Link, Unsupported, find_links
from .post import Media, Post

logger = logging.getLogger(__name__)

PER_USER = 3  # links one person can have downloading at once; the rest wait their turn
QUEUE_LIMIT = 30  # links one person can have in progress and waiting together


class Jobs:
    """Downloads in progress: a cap for the whole bot, and one per person so nobody crowds out the rest.

    Links over a person's cap wait in line rather than being turned away: forwarding a dozen at once is
    normal."""

    def __init__(self, parallel: int) -> None:
        self.slots = asyncio.Semaphore(parallel)
        self.per_user: Counter[int] = Counter()  # each person's links, downloading and waiting
        self.user_slots: dict[int, asyncio.Semaphore] = {}
        # links not being sent yet, each with an update for it alone: a stopping bot passes them on
        self.unsent: dict[asyncio.Task, dict] = {}
        self.idle = asyncio.Event()  # set while nothing is in progress, so a restart can wait for it
        self.idle.set()

    def start(self, user_id: int) -> None:
        self.per_user[user_id] += 1
        self.user_slots.setdefault(user_id, asyncio.Semaphore(PER_USER))
        self.idle.clear()

    def finish(self, user_id: int) -> None:
        self.per_user[user_id] -= 1
        if not self.per_user[user_id]:
            del self.per_user[user_id]
            del self.user_slots[user_id]
        if not self.per_user:
            self.idle.set()


class Texts:
    """Captions behind the Text buttons, the newest few thousand. A restart forgets them, and the button
    then says so. Ids start from the clock, so a button from before a restart can't meet a new caption."""

    LIMIT = 5000

    def __init__(self) -> None:
        self.items: OrderedDict[int, Post] = OrderedDict()
        self.next_id = int(time.time() * 1000)

    def add(self, author: str, text: str) -> int | None:
        if not text:
            return None
        self.next_id += 1
        self.items[self.next_id] = Post(author, text)
        while len(self.items) > self.LIMIT:
            self.items.popitem(last=False)
        return self.next_id

    def get(self, text_id: int) -> Post | None:
        return self.items.get(text_id)


def build_router() -> Router:
    """A new router for each dispatcher: aiogram attaches a router to one dispatcher only."""
    router = Router(name="main")
    router.message.register(cmd_start, CommandStart())
    router.message.register(cmd_help, Command("help"))
    router.message.register(on_text, F.text | F.caption)
    # stickers, voice notes and the like: say what the bot can do instead of staying silent
    router.message.register(fallback)
    router.callback_query.register(on_text_button, ui.TextCB.filter())
    return router


def replying(message: Message) -> ReplyParameters:
    """An answer quotes the message it is for, and still comes if that message was deleted meanwhile."""
    return ReplyParameters(message_id=message.message_id, allow_sending_without_reply=True)


async def cmd_start(message: Message) -> None:
    await message.answer(ui.WELCOME)


async def cmd_help(message: Message) -> None:
    await message.answer(ui.HELP)


async def on_text(
    message: Message, bot: Bot, config: Config, jobs: Jobs, texts: Texts, bot_username: str = ""
) -> None:
    entities = message.entities or message.caption_entities or []
    # a channel post often hides its link behind a word
    hidden = [(item.offset, item.url) for item in entities if item.type == "text_link" and item.url]
    try:
        links = find_links(message.text or message.caption or "", hidden)
    except Unsupported:
        await message.answer(ui.NOT_YET, reply_parameters=replying(message))
        return
    if not links:
        await message.answer(ui.NO_LINK)
        return
    user_id = message.from_user.id
    taken = []
    for link in links:
        if jobs.per_user[user_id] >= QUEUE_LIMIT:
            await message.answer(ui.BUSY, reply_parameters=replying(message))
            break
        jobs.start(user_id)  # counted at once, so a restart waits for the links still in line
        taken.append(link)

    async def saving(link: Link) -> None:
        try:
            await save(message, bot, link, config, jobs, texts, ui.signature(bot_username))
        finally:
            jobs.unsent.pop(asyncio.current_task(), None)
            jobs.finish(user_id)

    # each link of a message is its own download; an unexpected error still reaches on_error
    tasks = [asyncio.create_task(saving(link)) for link in taken]
    for task, link in zip(tasks, taken, strict=True):
        jobs.unsent[task] = handoff(message, link)
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for result in results:
        # a link passed on to the bot taking over is cancelled here
        if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError):
            raise result


def handoff(message: Message, link: Link) -> dict:
    """An update with this link alone, answered as a reply to the same message: what a stopping bot
    sends to the one taking over."""
    return {
        "update_id": 0,
        "message": {
            "message_id": message.message_id,
            "date": int(message.date.timestamp()),
            "chat": message.chat.model_dump(mode="json", exclude_none=True),
            "from": message.from_user.model_dump(mode="json", exclude_none=True),
            "text": link.url,
        },
    }


async def save(
    message: Message, bot: Bot, link: Link, config: Config, jobs: Jobs, texts: Texts, sign: str = ""
) -> None:
    reply = replying(message)
    async with Status(bot, message.chat.id) as status:
        with TemporaryDirectory(prefix="save-bot-") as temp:
            try:
                async with jobs.user_slots[message.from_user.id], jobs.slots:
                    link, found = await sources.collect(link, Path(temp), config)
            except fetch.FetchError as exc:
                jobs.unsent.pop(asyncio.current_task(), None)
                # the status goes first, or it would say "sending video" over the apology
                await status.stop()
                if not isinstance(exc, (fetch.NoVideo, fetch.TooLarge)):
                    logger.warning("Nothing to send for %s: %s", link.url, exc)
                await message.answer(
                    failure(exc), reply_markup=ui.original_kb(link.url), reply_parameters=reply
                )
                return
            # being sent now: passed on halfway, it would come twice
            jobs.unsent.pop(asyncio.current_task(), None)
            await status.switch(sending(found))
            try:
                await deliver(message, link, found, texts, reply, sign)
            except TelegramAPIError as exc:
                await status.stop()
                logger.warning("Telegram refused what came from %s: %s", link.url, exc)
                await message.answer(
                    ui.NOT_SENT, reply_markup=ui.original_kb(link.url), reply_parameters=reply
                )


def failure(exc: fetch.FetchError) -> str:
    if isinstance(exc, fetch.NoVideo):
        return ui.NO_VIDEO
    if isinstance(exc, fetch.TooLarge):
        return ui.TOO_LARGE
    return ui.FAILED


async def deliver(
    message: Message,
    link: Link,
    found: fetch.Video | Post,
    texts: Texts,
    reply: ReplyParameters,
    sign: str = "",
) -> None:
    """sign goes under the photos and videos, so a forwarded one still says where it came from."""
    if link.platform == "threads" and isinstance(found, Post):
        # on Threads the text is the post itself, so it comes right away
        await send_post(message, found, link.platform, ui.original_kb(link.url), reply, sign=sign)
        return
    # a caption under a reel or a photo is extra: it waits behind a button
    buttons = ui.original_kb(link.url, texts.add(found.author, found.text))
    if isinstance(found, Post):
        await send_post(message, found, link.platform, buttons, reply, with_text=False, sign=sign)
        return
    await message.answer_video(
        FSInputFile(found.path, filename=f"{link.platform}.mp4"),
        caption=sign or None,
        width=found.width,
        height=found.height,
        duration=found.duration,
        supports_streaming=True,
        reply_markup=buttons,
        reply_parameters=reply,
    )


async def send_post(
    message: Message,
    post: Post,
    platform: str,
    buttons: InlineKeyboardMarkup,
    reply: ReplyParameters,
    with_text: bool = True,
    sign: str = "",
) -> None:
    """Photos and videos first, as one message or albums, then the text with the buttons.

    With one photo or video, the buttons go under it, with the text as its caption if it is short.
    Without with_text, only the author is written and the text waits behind the Text button."""
    name = f"{platform}.mp4"
    shown = post if with_text else Post(post.author, "")
    room = ui.CAPTION_LIMIT - (ui.length(sign) + 2 if sign else 0)
    if len(post.media) == 1 and ui.fits(shown, room):
        caption = ui.signed(ui.pages(shown, room)[0], sign) or None
        await send_single(message, post.media[0], name, reply, caption, buttons)
        return
    caption = sign or None  # under the first photo or video only, so an album shows it once
    for start in range(0, len(post.media), 10):  # an album holds up to ten
        chunk = post.media[start : start + 10]
        if len(chunk) == 1:  # Telegram wants at least two in an album
            await send_single(message, chunk[0], name, reply, caption)
        else:
            items = [as_input(item, name, caption if n == 0 else None) for n, item in enumerate(chunk)]
            await message.answer_media_group(items, reply_parameters=reply)
        caption = None
    # an album can't carry buttons, so they come in a message after it
    texts = [page for page in ui.pages(shown) if page] or [ui.SOURCE[platform]]
    for n, page in enumerate(texts, start=1):
        # the buttons go under the last part of the text
        await message.answer(page, reply_markup=buttons if n == len(texts) else None, reply_parameters=reply)


async def on_text_button(query: CallbackQuery, callback_data: ui.TextCB, texts: Texts) -> None:
    """The caption, as a reply to the message with the button; the button then goes away."""
    post = texts.get(callback_data.id)
    if not post or not isinstance(query.message, Message):
        await query.answer(ui.TEXT_GONE, show_alert=True)
        return
    await query.answer()
    for page in ui.pages(post):
        await query.message.answer(page, reply_parameters=replying(query.message))
    if not query.message.reply_markup:
        return
    rest = [
        [button for button in row if button.callback_data != query.data]
        for row in query.message.reply_markup.inline_keyboard
    ]
    with contextlib.suppress(TelegramAPIError):
        await query.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=rest))


def as_input(item: Media, name: str, caption: str | None = None) -> InputMediaPhoto | InputMediaVideo:
    if item.kind == "video":
        return InputMediaVideo(
            media=FSInputFile(item.path, filename=name),
            caption=caption,
            width=item.width,
            height=item.height,
            duration=item.duration,
            supports_streaming=True,
        )
    return InputMediaPhoto(media=FSInputFile(item.path), caption=caption)


async def send_single(
    message: Message,
    item: Media,
    name: str,
    reply: ReplyParameters,
    caption: str | None = None,
    buttons: InlineKeyboardMarkup | None = None,
) -> None:
    if item.kind == "video":
        await message.answer_video(
            FSInputFile(item.path, filename=name),
            caption=caption,
            width=item.width,
            height=item.height,
            duration=item.duration,
            supports_streaming=True,
            reply_markup=buttons,
            reply_parameters=reply,
        )
    else:
        await message.answer_photo(
            FSInputFile(item.path), caption=caption, reply_markup=buttons, reply_parameters=reply
        )


class Status:
    """The line under the chat name while a link is in progress: "typing" while it downloads, then
    "sending photo" or "sending video" for what is really on its way.

    Telegram shows it for five seconds at a time, so it is renewed until the answer is in. It is
    stopped before an apology, so a failed link never says "sending video"."""

    def __init__(self, bot: Bot, chat_id: int) -> None:
        self.bot = bot
        self.chat_id = chat_id
        self.action = ChatAction.TYPING
        self.task: asyncio.Task | None = None

    async def __aenter__(self) -> Status:
        await self.show()
        self.task = asyncio.create_task(self.keep())
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.stop()

    async def keep(self) -> None:
        while True:
            await asyncio.sleep(4)
            await self.show()

    async def switch(self, action: ChatAction) -> None:
        if action != self.action and self.task:
            self.action = action
            await self.show()

    async def stop(self) -> None:
        """Waits for the task to end, so no status can arrive after the message that follows."""
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
            self.task = None

    async def show(self) -> None:
        with contextlib.suppress(TelegramAPIError):
            await self.bot.send_chat_action(self.chat_id, self.action)


def sending(found: fetch.Video | Post) -> ChatAction:
    """What is on its way, once it is downloaded."""
    if isinstance(found, fetch.Video) or any(item.kind == "video" for item in found.media):
        return ChatAction.UPLOAD_VIDEO
    if found.media:
        return ChatAction.UPLOAD_PHOTO
    return ChatAction.TYPING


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
