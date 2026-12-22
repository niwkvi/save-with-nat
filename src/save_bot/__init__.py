"""Save with Nat: a Telegram bot that shows posts from Instagram, TikTok and Threads in the chat."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import os
import signal

import aiohttp
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramUnauthorizedError
from aiogram.types import BotCommand, CallbackQuery, LinkPreviewOptions, Message
from aiogram.webhook.aiohttp_server import SimpleRequestHandler
from aiohttp import web

from . import handlers, ui
from .config import Config, load_config

COMMANDS = [
    BotCommand(command="start", description="Start"),
    BotCommand(command="help", description="How it works"),
]
SHORT_DESCRIPTION = "Send a link from Instagram, TikTok or Threads and see the post right here"
# shown in an empty chat with the bot: the same line as the bio
DESCRIPTION = SHORT_DESCRIPTION


async def setup_profile(bot: Bot) -> None:
    try:
        await bot.set_my_commands(COMMANDS)
        if (await bot.get_my_description()).description != DESCRIPTION:
            await bot.set_my_description(DESCRIPTION)
        if (await bot.get_my_short_description()).short_description != SHORT_DESCRIPTION:
            await bot.set_my_short_description(SHORT_DESCRIPTION)
    except TelegramAPIError as exc:  # profile setup is cosmetic and must not block startup
        logging.warning("Could not update bot profile: %s", exc)


def gate(allowed: frozenset[int]) -> Router:
    """With ALLOWED_USERS set, everyone else gets one polite line and nothing is downloaded for them."""
    router = Router(name="gate")

    @router.message(~F.from_user.id.in_(allowed))
    async def private(message: Message) -> None:
        await message.answer(ui.PRIVATE)

    @router.callback_query(~F.from_user.id.in_(allowed))
    async def private_button(query: CallbackQuery) -> None:
        await query.answer(ui.PRIVATE, show_alert=True)

    return router


def build_dispatcher(config: Config) -> Dispatcher:
    """Wire handlers and dependencies."""
    dp = Dispatcher()
    dp["config"] = config
    dp["jobs"] = handlers.Jobs(config.max_parallel_jobs)
    dp["texts"] = handlers.Texts()
    dp["admin_chat_id"] = config.admin_chat_id
    # links posted in a group are not meant for the bot
    dp.message.filter(F.chat.type == ChatType.PRIVATE)
    dp.errors.register(handlers.on_error)
    if config.allowed_users:
        dp.include_router(gate(config.allowed_users))
    dp.include_router(handlers.build_router())
    return dp


WEBHOOK_PATH = "/webhook"


def webhook_secret(token: str) -> str:
    """Telegram sends it with every update, so the webhook ignores anyone else. Made from the token."""
    return hashlib.sha256(token.encode()).hexdigest()


def web_app(dp: Dispatcher, bot: Bot) -> web.Application:
    """The webhook, and a status page on / for uptime monitors."""

    # Render names the commit it runs, so a deploy can be checked from outside
    commit = os.getenv("RENDER_GIT_COMMIT", "")[:7]

    async def page(_: web.Request) -> web.Response:
        return web.Response(text=f"Save with Nat running {commit}".rstrip())

    app = web.Application()
    app.router.add_get("/", page)
    # updates are handled in the background, so Telegram gets its answer at once
    SimpleRequestHandler(dp, bot, secret_token=webhook_secret(bot.token)).register(app, path=WEBHOOK_PATH)
    return app


async def prepare_polling(bot: Bot, take_over: bool) -> None:
    """Polling and a webhook can't coexist. A webhook that is set means the bot runs somewhere else,
    and polling here would take its updates away, so it is only cleared when asked to."""
    url = (await bot.get_webhook_info()).url
    if url and not take_over:
        raise SystemExit(
            f"This token is already served by a webhook at {url}. Polling here would take its updates "
            "away. Use a separate test bot for local runs, or set TAKE_OVER_WEBHOOK=1 to move the bot here."
        )
    await bot.delete_webhook()


async def serve(port: int, app: web.Application) -> web.AppRunner:
    """Some hosts only keep a service that answers HTTP on $PORT."""
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port).start()
    return runner


async def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = load_config()
    dp = build_dispatcher(config)
    defaults = DefaultBotProperties(
        parse_mode=ParseMode.HTML, link_preview=LinkPreviewOptions(is_disabled=True)
    )
    session = None
    if config.bot_api_url:
        # a local Bot API server takes files up to 2000 MB instead of 50; uploads can take a while
        session = AiohttpSession(
            api=TelegramAPIServer.from_base(config.bot_api_url, is_local=True), timeout=600
        )
    # the context manager closes the HTTP session even when startup fails
    async with Bot(config.bot_token, session=session, default=defaults) as bot:
        try:
            me = await bot.me()
        except TelegramUnauthorizedError:
            raise SystemExit("Telegram rejected BOT_TOKEN. Check the token from @BotFather.") from None
        logging.info("Running as @%s", me.username)
        dp["bot_username"] = me.username or ""  # signs what the bot sends
        await setup_profile(bot)
        if config.port and config.webhook_url:
            # Telegram posts every update to the bot's address; on a host that sleeps when idle
            # (Render's free plan) that also wakes it up. The webhook stays set while asleep
            runner = await serve(config.port, web_app(dp, bot))
            await bot.set_webhook(
                config.webhook_url + WEBHOOK_PATH,
                secret_token=webhook_secret(bot.token),
                allowed_updates=dp.resolve_used_update_types(),
            )
            logging.info("Taking updates by webhook at %s%s", config.webhook_url, WEBHOOK_PATH)
            # Render stops the old instance with SIGTERM once a new one is up, and Python would end at
            # once on it: caught, it lets the links still in line be sent first, while the server stays up
            stop = asyncio.Event()
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGTERM, signal.SIGINT):
                loop.add_signal_handler(sig, stop.set)
            try:
                await stop.wait()
                await finish_in_progress(dp, config.webhook_url + WEBHOOK_PATH, webhook_secret(bot.token))
            finally:
                await runner.cleanup()
            return
        await prepare_polling(bot, config.take_over_webhook)
        # a stop signal ends polling, but links already in progress are still sent before the bot exits
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types(), close_bot_session=False)
        await finish_in_progress(dp)


FINISH_TIMEOUT = 150  # seconds a stopping bot waits for links in progress
# Render's free plan stops the old instance 30 seconds after asking: by then the links not yet being
# sent go to the new one, through the webhook, which Render already points there
HANDOFF_AFTER = 20
SENDING_TIMEOUT = 8  # for what is being sent at that moment to finish


async def finish_in_progress(dp: Dispatcher, webhook: str | None = None, secret: str | None = None) -> None:
    jobs: handlers.Jobs = dp["jobs"]
    if jobs.idle.is_set():
        return
    logging.info("Finishing the links in progress before stopping")
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(jobs.idle.wait(), HANDOFF_AFTER if webhook else FINISH_TIMEOUT)
    if jobs.idle.is_set() or not webhook:
        return
    passed = list(jobs.unsent.items())
    for task, _ in passed:
        task.cancel()
    logging.info("Passing %d links on to the bot taking over", len(passed))
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
        for _, update in passed:
            try:
                async with session.post(
                    webhook, json=update, headers={"X-Telegram-Bot-Api-Secret-Token": secret or ""}
                ) as response:
                    response.raise_for_status()
            except (aiohttp.ClientError, TimeoutError) as exc:
                logging.warning("Could not pass on %s: %s", update["message"]["text"], exc)
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(jobs.idle.wait(), SENDING_TIMEOUT)


def main() -> None:
    asyncio.run(run())
