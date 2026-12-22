"""Messages through the real dispatcher, with Telegram and the download replaced by stand-ins."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from aiogram import Bot
from aiogram.methods import (
    AnswerCallbackQuery,
    EditMessageReplyMarkup,
    SendChatAction,
    SendMediaGroup,
    SendMessage,
    SendPhoto,
    SendVideo,
)
from aiogram.types import Update

from save_bot import build_dispatcher, fetch, handlers, sources, threads, ui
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
        "proxy_for": frozenset(),
        "bot_api_url": None,
        "port": None,
        "webhook_url": None,
        "take_over_webhook": False,
        "admin_chat_id": None,
    }
    return Config(**(values | overrides))


def message(
    text: str, user: int = NAT, chat_type: str = "private", update_id: int = 1, hidden: list | None = None
) -> Update:
    chat_id = user if chat_type == "private" else -100
    # links behind words: (offset, length, url)
    entities = [{"type": "text_link", "offset": o, "length": n, "url": u} for o, n, u in hidden or []]
    return Update.model_validate(
        {
            "update_id": update_id,
            "message": {
                "message_id": 10 + update_id,
                "date": 0,
                "text": text,
                "entities": entities,
                "chat": {"id": chat_id, "type": chat_type},
                "from": {"id": user, "is_bot": False, "first_name": "Nat"},
            },
        }
    )


async def deliver(
    updates: list[Update], fake_fetch, cfg: Config | None = None, actions: bool = False
) -> list:
    """Feed updates one after another and return every call the bot made to Telegram.

    The "typing" and "sending video" statuses are left out unless actions is set."""
    dp = build_dispatcher(cfg or config())
    async with Bot(TOKEN) as bot:
        with (
            patch.object(Bot, "__call__", new_callable=AsyncMock) as telegram,
            patch.object(fetch, "fetch_video", side_effect=fake_fetch),
        ):
            await asyncio.gather(*(dp.feed_update(bot, update) for update in updates))
            calls = [c.args[0] for c in telegram.await_args_list]
            return calls if actions else [c for c in calls if not isinstance(c, SendChatAction)]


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
        message("https://www.instagram.com/stories/nat/123/", update_id=2),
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


def links_at_once(count: int) -> tuple[list, int]:
    """Send count links at once while downloads hang; what came out, and the most downloading together."""
    release = asyncio.Event()
    running = most = 0

    async def slow(*args, **kwargs):
        nonlocal running, most
        running += 1
        most = max(most, running)
        await release.wait()
        running -= 1
        return await sample(*args, **kwargs)

    async def scenario() -> list:
        updates = [message(REEL, update_id=i) for i in range(1, count + 1)]
        task = asyncio.create_task(deliver(updates, slow, config(max_parallel_jobs=10)))
        await asyncio.sleep(0.05)
        release.set()
        return await task

    return asyncio.run(scenario()), most


def test_links_over_the_cap_wait_their_turn() -> None:
    calls, most = links_at_once(handlers.PER_USER + 4)
    assert texts(calls) == []
    assert sum(isinstance(c, SendVideo) for c in calls) == handlers.PER_USER + 4
    assert most == handlers.PER_USER


def test_one_person_cannot_queue_endless_links() -> None:
    calls, _ = links_at_once(handlers.QUEUE_LIMIT + 1)
    assert texts(calls) == [ui.BUSY]
    assert sum(isinstance(c, SendVideo) for c in calls) == handlers.QUEUE_LIMIT


def test_unexpected_errors_reach_the_user_and_the_admin() -> None:
    calls = asyncio.run(
        deliver([message(REEL)], AsyncMock(side_effect=RuntimeError("boom")), config(admin_chat_id=99))
    )
    assert calls[0].text == ui.ERROR
    assert calls[1].chat_id == 99
    assert "RuntimeError: boom" in calls[1].text


THREAD = "https://www.threads.com/@nat.k/post/DhPost_1"


def thread_post(kinds: list[str], text: str = "Words & more"):
    async def fetch_post(link, directory: Path, max_bytes, proxy=None, cookies=None) -> threads.Post:
        media = []
        for n, kind in enumerate(kinds):
            path = directory / f"{n}.{'mp4' if kind == 'video' else 'jpg'}"
            path.write_bytes(b"x")
            media.append(
                threads.Media(kind, "https://cdn.example/x", path, 720, 1280, 5 if kind == "video" else None)
            )
        return threads.Post("nat.k", text, media)

    return fetch_post


def deliver_thread(fake_post, text: str = THREAD, actions: bool = False) -> list:
    async def scenario() -> list:
        with (
            patch.object(threads, "fetch_post", side_effect=fake_post),
            patch.object(fetch, "resolve", AsyncMock(side_effect=lambda link, proxy=None: link)),
        ):
            return await deliver([message(text)], sample, actions=actions)

    return asyncio.run(scenario())


def test_a_threads_carousel_comes_as_an_album_then_the_text() -> None:
    album, words = deliver_thread(thread_post(["video", "photo", "photo"]))
    assert isinstance(album, SendMediaGroup)
    assert [m.type for m in album.media] == ["video", "photo", "photo"]
    assert album.media[0].width == 720
    assert words.text == "<b>@nat.k</b>\n\nWords &amp; more"
    assert words.reply_markup.inline_keyboard[0][0].url == THREAD


def test_one_photo_carries_the_text_as_its_caption() -> None:
    [photo] = deliver_thread(thread_post(["photo"]))
    assert isinstance(photo, SendPhoto)
    assert photo.caption == "<b>@nat.k</b>\n\nWords &amp; more"
    assert photo.reply_markup.inline_keyboard[0][0].url == THREAD


def test_long_text_goes_in_its_own_messages_and_eleven_items_in_two_albums() -> None:
    calls = deliver_thread(thread_post(["photo"] * 11, text="e" * 5000))
    assert [type(c) for c in calls] == [SendMediaGroup, SendPhoto, SendMessage, SendMessage]
    assert len(calls[0].media) == 10
    assert calls[1].caption is None
    assert all(ui.length(c.text.replace("<b>", "").replace("</b>", "")) <= ui.TEXT_LIMIT for c in calls[2:])
    assert calls[2].reply_markup is None and calls[3].reply_markup


def test_a_text_only_thread() -> None:
    [words] = deliver_thread(thread_post([]))
    assert words.text.startswith("<b>@nat.k</b>")


def press(callback_data: str, markup: dict | None, update_id: int = 50) -> Update:
    """Nat pressing a button under a message the bot sent."""
    return Update.model_validate(
        {
            "update_id": update_id,
            "callback_query": {
                "id": "q1",
                "chat_instance": "c1",
                "data": callback_data,
                "from": {"id": NAT, "is_bot": False, "first_name": "Nat"},
                "message": {
                    "message_id": 99,
                    "date": 1,  # Telegram marks messages a bot can no longer reach with date 0
                    "chat": {"id": NAT, "type": "private"},
                    "from": {"id": 1, "is_bot": True, "first_name": "Save with Nat"},
                    "video": {
                        "file_id": "v",
                        "file_unique_id": "v",
                        "width": 720,
                        "height": 1280,
                        "duration": 5,
                    },
                    "reply_markup": markup,
                },
            },
        }
    )


async def captioned(link, directory: Path, max_bytes, cookies=None, proxy=None) -> fetch.Video:
    video = await sample(link, directory, max_bytes)
    return fetch.Video(video.path, 720, 1280, 12, text="Indiana Jones & friends", author="nat.k")


def test_a_caption_waits_behind_the_text_button() -> None:
    async def scenario() -> tuple[list, list]:
        dp = build_dispatcher(config())
        async with Bot(TOKEN) as bot:
            with (
                patch.object(Bot, "__call__", new_callable=AsyncMock) as telegram,
                patch.object(fetch, "fetch_video", side_effect=captioned),
            ):
                await dp.feed_update(bot, message(REEL))
                [video] = [c.args[0] for c in telegram.await_args_list if isinstance(c.args[0], SendVideo)]
                markup = video.reply_markup.model_dump(exclude_none=True)
                telegram.reset_mock()
                await dp.feed_update(
                    bot, press(video.reply_markup.inline_keyboard[0][0].callback_data, markup)
                )
                return [video], [c.args[0] for c in telegram.await_args_list]

    [video], after = asyncio.run(scenario())
    assert video.caption is None
    assert [b.text for b in video.reply_markup.inline_keyboard[0]] == ["📝 Text", "🔗 Open"]
    answered, text, edited = after
    assert isinstance(answered, AnswerCallbackQuery)
    assert text.text == "<b>@nat.k</b>\n\nIndiana Jones &amp; friends"
    assert text.reply_parameters.message_id == 99
    # the text button is gone, the link to the post stays
    assert isinstance(edited, EditMessageReplyMarkup)
    assert [b.text for b in edited.reply_markup.inline_keyboard[0]] == ["🔗 Open"]


def test_no_caption_no_text_button() -> None:
    [video] = asyncio.run(deliver([message(REEL)], sample))
    assert [b.text for b in video.reply_markup.inline_keyboard[0]] == ["🔗 Open"]


def test_a_text_button_from_before_a_restart() -> None:
    markup = {"inline_keyboard": [[{"text": "📝 Text", "callback_data": "t:1"}]]}
    [answer] = asyncio.run(deliver([press("t:1", markup)], sample))
    assert isinstance(answer, AnswerCallbackQuery)
    assert (answer.text, answer.show_alert) == (ui.TEXT_GONE, True)


def test_an_instagram_album_keeps_its_caption_behind_the_button() -> None:
    album_post = thread_post(["photo", "photo"], text="Long caption")

    async def no_video(*_, **__):
        raise fetch.FetchError("There is no video in this post")

    async def scenario() -> list:
        with (
            patch.object(fetch, "resolve", AsyncMock(side_effect=lambda link, proxy=None: link)),
            patch.object(sources.gallery, "fetch_gallery", AsyncMock()),
            patch.object(sources.instagram, "fetch_embed", AsyncMock(side_effect=album_post)),
        ):
            return await deliver([message("https://www.instagram.com/p/P1/")], no_video)

    album, footer = asyncio.run(scenario())
    assert isinstance(album, SendMediaGroup)
    assert footer.text == "<b>@nat.k</b>"
    assert [b.text for b in footer.reply_markup.inline_keyboard[0]] == ["📝 Text", "🔗 Open"]


def test_every_link_of_a_message_comes_back() -> None:
    text = f"{REEL}\nhttps://vm.tiktok.com/ZM1/\nhttps://www.instagram.com/reel/R2/"
    calls = asyncio.run(deliver([message(text)], sample))
    assert sum(isinstance(c, SendVideo) for c in calls) == 3
    assert texts(calls) == []


def test_a_link_hidden_behind_a_word() -> None:
    calls = asyncio.run(deliver([message("watch this", hidden=[(0, 5, REEL)])], sample))
    assert sum(isinstance(c, SendVideo) for c in calls) == 1


def test_a_message_over_the_cap_saves_what_fits() -> None:
    links = "\n".join(f"https://www.instagram.com/reel/R{n}/" for n in range(handlers.QUEUE_LIMIT + 2))
    calls = asyncio.run(deliver([message(links)], sample, config(max_parallel_jobs=10)))
    assert texts(calls) == [ui.BUSY]
    assert sum(isinstance(c, SendVideo) for c in calls) == handlers.QUEUE_LIMIT


def test_a_stopping_bot_waits_for_links_in_progress() -> None:
    from save_bot import finish_in_progress

    async def scenario() -> None:
        dp = build_dispatcher(config())
        jobs: handlers.Jobs = dp["jobs"]
        jobs.start(NAT)
        waiting = asyncio.create_task(finish_in_progress(dp))
        await asyncio.sleep(0.01)
        assert not waiting.done()
        jobs.finish(NAT)
        await asyncio.wait_for(waiting, 1)
        assert jobs.idle.is_set() and not jobs.per_user

    asyncio.run(scenario())


def test_a_stopping_bot_passes_links_still_waiting_to_the_next_one() -> None:
    from aiohttp import web

    import save_bot

    received: list[tuple[str, dict]] = []

    async def webhook(request: web.Request) -> web.Response:
        received.append((request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), await request.json()))
        return web.Response()

    async def hang(*args, **kwargs):
        await asyncio.Event().wait()

    async def scenario() -> list:
        app = web.Application()
        app.router.add_post("/webhook", webhook)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        dp = build_dispatcher(config())
        try:
            async with Bot(TOKEN) as bot:
                with (
                    patch.object(Bot, "__call__", new_callable=AsyncMock) as telegram,
                    patch.object(fetch, "fetch_video", side_effect=hang),
                    patch.object(save_bot, "HANDOFF_AFTER", 0.05),
                ):
                    text = f"{REEL} https://vm.tiktok.com/ZM1/"
                    handling = asyncio.create_task(dp.feed_update(bot, message(text, update_id=7)))
                    await asyncio.sleep(0.05)
                    url = f"http://127.0.0.1:{port}/webhook"
                    await asyncio.wait_for(save_bot.finish_in_progress(dp, url, "s3cret"), 5)
                    await asyncio.wait_for(handling, 1)
                    assert dp["jobs"].idle.is_set()
                    return [c.args[0] for c in telegram.call_args_list]
        finally:
            await runner.cleanup()

    calls = asyncio.run(scenario())
    assert texts(calls) == []  # nothing was sent from here: the next bot answers
    assert sorted(update["message"]["text"] for _, update in received) == sorted(
        [REEL, "https://vm.tiktok.com/ZM1/"]
    )
    for secret, update in received:
        assert secret == "s3cret"
        assert update["message"]["message_id"] == 17  # answered as a reply to the same message
        assert update["message"]["from"]["id"] == NAT


def statuses(calls: list) -> list[str]:
    return [c.action for c in calls if isinstance(c, SendChatAction)]


def test_a_failed_link_never_says_sending_video() -> None:
    calls = asyncio.run(deliver([message(REEL)], AsyncMock(side_effect=fetch.FetchError("x")), actions=True))
    assert statuses(calls) == ["typing"]
    # the apology is the last word: no status can come after it
    assert isinstance(calls[-1], SendMessage) and calls[-1].text == ui.FAILED


def test_a_video_is_sent_as_a_video() -> None:
    calls = asyncio.run(deliver([message(REEL)], sample, actions=True))
    assert statuses(calls) == ["typing", "upload_video"]
    assert isinstance(calls[-1], SendVideo)


def test_photos_are_sent_as_photos() -> None:
    calls = deliver_thread(thread_post(["photo", "photo"]), actions=True)
    assert statuses(calls) == ["typing", "upload_photo"]
    assert isinstance(calls[-1], SendMessage)


def test_a_carousel_with_a_video_is_sent_as_video() -> None:
    assert statuses(deliver_thread(thread_post(["photo", "video"]), actions=True)) == [
        "typing",
        "upload_video",
    ]


def test_text_alone_stays_typing() -> None:
    assert statuses(deliver_thread(thread_post([]), actions=True)) == ["typing"]


def test_when_telegram_refuses_the_upload_the_apology_comes_last() -> None:
    from aiogram.exceptions import TelegramBadRequest

    async def scenario() -> list:
        dp = build_dispatcher(config())
        async with Bot(TOKEN) as bot:

            async def telegram(method, *_, **__):
                if isinstance(method, SendVideo):
                    raise TelegramBadRequest(method, "file is too big")
                return True

            with (
                patch.object(Bot, "__call__", new_callable=AsyncMock, side_effect=telegram) as calls,
                patch.object(fetch, "fetch_video", side_effect=sample),
            ):
                await dp.feed_update(bot, message(REEL))
                return [c.args[0] for c in calls.await_args_list]

    calls = asyncio.run(scenario())
    assert statuses(calls) == ["typing", "upload_video"]
    assert isinstance(calls[-1], SendMessage) and calls[-1].text == ui.NOT_SENT


def test_a_text_button_on_a_message_whose_buttons_are_gone() -> None:
    async def scenario() -> list:
        dp = build_dispatcher(config())
        text_id = dp["texts"].add("nat.k", "Hello")
        update = press(f"t:{text_id}", None)
        async with Bot(TOKEN) as bot:
            with patch.object(Bot, "__call__", new_callable=AsyncMock) as telegram:
                await dp.feed_update(bot, update)
                return [c.args[0] for c in telegram.await_args_list]

    answered, text = asyncio.run(scenario())
    assert isinstance(answered, AnswerCallbackQuery)
    assert text.text == "<b>@nat.k</b>\n\nHello"


def test_every_answer_to_a_link_still_comes_if_the_link_was_deleted() -> None:
    for fake in (sample, AsyncMock(side_effect=fetch.FetchError("x"))):
        calls = asyncio.run(deliver([message(REEL)], fake))
        assert all(c.reply_parameters.allow_sending_without_reply for c in calls)
    calls = asyncio.run(deliver([message("https://www.instagram.com/stories/nat/1/")], sample))
    assert calls[0].reply_parameters.allow_sending_without_reply
