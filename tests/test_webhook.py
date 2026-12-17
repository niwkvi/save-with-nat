"""The web server: status page, and the webhook that only accepts Telegram's secret."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot, Dispatcher
from aiogram.types import Message
from aiohttp.test_utils import TestClient, TestServer

from save_bot import WEBHOOK_PATH, prepare_polling, web_app, webhook_secret

TOKEN = "123456:TEST-token"
UPDATE = {
    "update_id": 1,
    "message": {
        "message_id": 1,
        "date": 0,
        "chat": {"id": 7, "type": "private"},
        "from": {"id": 7, "is_bot": False, "first_name": "Nat"},
        "text": "hi",
    },
}


def test_status_page_and_webhook() -> None:
    async def scenario() -> None:
        dp = Dispatcher()
        seen: list[str] = []

        @dp.message()
        async def remember(message: Message) -> None:
            seen.append(message.text or "")

        async with Bot(TOKEN) as bot, TestClient(TestServer(web_app(dp, bot))) as client:
            page = await client.get("/")
            assert page.status == 200
            assert "running" in await page.text()

            stranger = await client.post(WEBHOOK_PATH, json=UPDATE)
            assert stranger.status == 401

            telegram = await client.post(
                WEBHOOK_PATH, json=UPDATE, headers={"X-Telegram-Bot-Api-Secret-Token": webhook_secret(TOKEN)}
            )
            assert telegram.status == 200
            for _ in range(50):  # the update is handled in the background
                if seen:
                    break
                await asyncio.sleep(0.01)
            assert seen == ["hi"]

    asyncio.run(scenario())


def test_polling_leaves_a_working_webhook_alone() -> None:
    bot = AsyncMock()
    bot.get_webhook_info.return_value.url = "https://bot.example.com/webhook"
    with pytest.raises(SystemExit):
        asyncio.run(prepare_polling(bot, take_over=False))
    bot.delete_webhook.assert_not_awaited()
    asyncio.run(prepare_polling(bot, take_over=True))
    bot.delete_webhook.assert_awaited_once()
