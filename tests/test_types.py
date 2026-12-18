"""Every kind of post from every platform, through the whole bot: which tool reads it, what is sent,
with which captions and buttons, and what the Text button shows.

Only the downloaders are replaced, by stand-ins that leave files as the real ones would."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiogram import Bot
from aiogram.methods import SendChatAction, SendMediaGroup, SendMessage, SendPhoto, SendVideo
from test_flow import TOKEN, config, message, press

from save_bot import build_dispatcher, fetch, gallery, instagram, threads, ui
from save_bot.links import canonical
from save_bot.post import Media, Post

TEXT, OPEN = "📝 Text", "🔗 Open"


def video(text: str = "", author: str = "nat.k"):
    """yt-dlp that finds one video."""

    async def fake(link, directory: Path, *_, **__) -> fetch.Video:
        path = directory / "video.mp4"
        path.write_bytes(b"video")
        return fetch.Video(path, 1080, 1920, 15, text=text, author=author)

    return fake


def post(kinds: str, text: str = "", author: str = "nat.k"):
    """gallery-dl, the Instagram embed page or Threads, finding photos (p) and videos (v)."""

    async def fake(link, directory: Path, *_, **__) -> Post:
        media = []
        for n, kind in enumerate(kinds):
            name = "video" if kind == "v" else "photo"
            path = directory / f"{n:03}.{'mp4' if kind == 'v' else 'jpg'}"
            path.write_bytes(b"x")
            media.append(Media(name, "", path, 1080, 1350, 7 if kind == "v" else None))
        return Post(author, text, media)

    return fake


def fails(error: type[fetch.FetchError] = fetch.FetchError):
    async def fake(*_, **__):
        raise error("not here")

    return fake


def run(
    url: str,
    *,
    ytdlp=None,
    gallery_dl=None,
    embed=None,
    thread=None,
    cookies: Path | None = None,
    leads_to: str | None = None,
    username: str = "",
) -> tuple[list[tuple], list[str]]:
    """Send the link, then press Text if a message has it.

    Returns what the bot sent, in a readable shape, and the messages the button gave."""
    unused = AsyncMock(side_effect=AssertionError("this tool should not be asked"))

    async def resolve(link, proxy=None):
        return canonical(leads_to) if leads_to and link.share else link

    async def scenario() -> tuple[list, list]:
        dp = build_dispatcher(config(cookies=cookies))
        if username:
            dp["bot_username"] = username
        async with Bot(TOKEN) as bot:
            with (
                patch.object(Bot, "__call__", new_callable=AsyncMock) as telegram,
                patch.object(fetch, "resolve", side_effect=resolve),
                patch.object(fetch, "fetch_video", AsyncMock(side_effect=ytdlp) if ytdlp else unused),
                patch.object(
                    gallery, "fetch_gallery", AsyncMock(side_effect=gallery_dl) if gallery_dl else unused
                ),
                patch.object(instagram, "fetch_embed", AsyncMock(side_effect=embed) if embed else unused),
                patch.object(threads, "fetch_post", AsyncMock(side_effect=thread) if thread else unused),
            ):
                await dp.feed_update(bot, message(url))
                sent = [
                    c.args[0] for c in telegram.await_args_list if not isinstance(c.args[0], SendChatAction)
                ]
                telegram.reset_mock()
                for call in sent:
                    markup = getattr(call, "reply_markup", None)
                    button = markup and next((b for b in markup.inline_keyboard[0] if b.text == TEXT), None)
                    if button:
                        await dp.feed_update(
                            bot, press(button.callback_data, markup.model_dump(exclude_none=True))
                        )
                        break
                after = [c.args[0] for c in telegram.await_args_list]
                return sent, after

    sent, after = asyncio.run(scenario())
    shown = [c.text for c in after if isinstance(c, SendMessage)]
    return [shape(call) for call in sent], shown


def shape(call) -> tuple:
    def buttons() -> list[str]:
        markup = call.reply_markup
        return [b.text for row in markup.inline_keyboard for b in row] if markup else []

    if isinstance(call, SendVideo):
        return ("video", call.caption, buttons())
    if isinstance(call, SendPhoto):
        return ("photo", call.caption, buttons())
    if isinstance(call, SendMediaGroup):
        captions = [m.caption for m in call.media if m.caption]
        return ("album", "".join(m.type[0] for m in call.media), *captions)
    assert isinstance(call, SendMessage)
    return ("text", call.text, buttons())


def open_url(url: str, **tools) -> str:
    """Where the Open button leads."""

    async def scenario() -> str:
        dp = build_dispatcher(config())
        async with Bot(TOKEN) as bot:
            with (
                patch.object(Bot, "__call__", new_callable=AsyncMock) as telegram,
                patch.object(fetch, "resolve", AsyncMock(side_effect=tools["resolve"])),
                patch.object(fetch, "fetch_video", AsyncMock(side_effect=tools["ytdlp"])),
            ):
                await dp.feed_update(bot, message(url))
                [sent] = [c.args[0] for c in telegram.await_args_list if isinstance(c.args[0], SendVideo)]
                return sent.reply_markup.inline_keyboard[0][-1].url

    return asyncio.run(scenario())


CAPTION = "Morning light & coffee <3\n\nSecond line #slow"
CAPTION_HTML = "<b>@nat.k</b>\n\nMorning light &amp; coffee &lt;3\n\nSecond line #slow"
AUTHOR = "<b>@nat.k</b>"


# Instagram


def test_instagram_reel_with_a_caption() -> None:
    sent, shown = run("https://www.instagram.com/reel/R1/", ytdlp=video(CAPTION))
    assert sent == [("video", None, [TEXT, OPEN])]
    assert shown == [CAPTION_HTML]


def test_instagram_reel_without_a_caption() -> None:
    assert run("https://www.instagram.com/reel/R1/", ytdlp=video()) == ([("video", None, [OPEN])], [])


def test_instagram_video_post() -> None:
    sent, shown = run("https://www.instagram.com/p/P1/", ytdlp=video(CAPTION))
    assert sent == [("video", None, [TEXT, OPEN])]
    assert shown == [CAPTION_HTML]


def test_instagram_photo_with_cookies() -> None:
    sent, shown = run(
        "https://www.instagram.com/p/P1/", ytdlp=fails(), gallery_dl=post("p", CAPTION), cookies=Path("c.txt")
    )
    assert sent == [("photo", AUTHOR, [TEXT, OPEN])]
    assert shown == [CAPTION_HTML]


def test_instagram_carousel_of_photos() -> None:
    sent, shown = run(
        "https://www.instagram.com/p/P1/",
        ytdlp=fails(),
        gallery_dl=post("ppp", CAPTION),
        cookies=Path("c.txt"),
    )
    assert sent == [("album", "ppp"), ("text", AUTHOR, [TEXT, OPEN])]
    assert shown == [CAPTION_HTML]


def test_instagram_carousel_of_photos_and_videos() -> None:
    sent, _ = run(
        "https://www.instagram.com/p/P1/", ytdlp=fails(), gallery_dl=post("pvpv"), cookies=Path("c.txt")
    )
    assert sent == [("album", "pvpv"), ("text", AUTHOR, [OPEN])]


def test_instagram_carousel_of_twenty() -> None:
    sent, _ = run(
        "https://www.instagram.com/p/P1/", ytdlp=fails(), gallery_dl=post("p" * 20), cookies=Path("c.txt")
    )
    assert sent == [("album", "p" * 10), ("album", "p" * 10), ("text", AUTHOR, [OPEN])]


def test_instagram_carousel_of_eleven_sends_the_last_one_alone() -> None:
    sent, _ = run(
        "https://www.instagram.com/p/P1/", ytdlp=fails(), gallery_dl=post("p" * 11), cookies=Path("c.txt")
    )
    assert sent == [("album", "p" * 10), ("photo", None, []), ("text", AUTHOR, [OPEN])]


def test_instagram_photo_without_cookies_comes_from_the_embed_page() -> None:
    sent, shown = run("https://www.instagram.com/p/P1/", ytdlp=fails(), embed=post("p", CAPTION))
    assert sent == [("photo", AUTHOR, [TEXT, OPEN])]
    assert shown == [CAPTION_HTML]


def test_instagram_photo_when_cookies_fail_too() -> None:
    sent, _ = run(
        "https://www.instagram.com/p/P1/",
        ytdlp=fails(),
        gallery_dl=fails(),
        embed=post("p"),
        cookies=Path("c.txt"),
    )
    assert sent == [("photo", AUTHOR, [OPEN])]


def test_instagram_post_without_author_or_caption() -> None:
    sent, _ = run("https://www.instagram.com/p/P1/", ytdlp=fails(), embed=post("pp", author=""))
    assert sent == [("album", "pp"), ("text", "From Instagram", [OPEN])]


def test_instagram_private_or_removed() -> None:
    sent, _ = run("https://www.instagram.com/reel/R1/", ytdlp=fails())
    assert sent == [("text", ui.FAILED, [OPEN])]


def test_instagram_post_nobody_can_read() -> None:
    sent, _ = run("https://www.instagram.com/p/P1/", ytdlp=fails(), embed=fails())
    assert sent == [("text", ui.FAILED, [OPEN])]


def test_instagram_share_link_opens_the_post() -> None:
    url = open_url(
        "https://www.instagram.com/share/reel/Tok3n/",
        resolve=lambda link, proxy=None: canonical("https://www.instagram.com/reel/R1/"),
        ytdlp=video(),
    )
    assert url == "https://www.instagram.com/reel/R1/"


def test_instagram_video_over_the_limit() -> None:
    sent, _ = run("https://www.instagram.com/reel/R1/", ytdlp=fails(fetch.TooLarge))
    assert sent == [("text", ui.TOO_LARGE, [OPEN])]


# TikTok


def test_tiktok_video_with_a_caption() -> None:
    sent, shown = run("https://www.tiktok.com/@nat.k/video/1", ytdlp=video("Bedrock! #fyp"))
    assert sent == [("video", None, [TEXT, OPEN])]
    assert shown == ["<b>@nat.k</b>\n\nBedrock! #fyp"]


def test_tiktok_video_without_a_caption() -> None:
    assert run("https://vm.tiktok.com/ZM1/", ytdlp=video())[0] == [("video", None, [OPEN])]


def test_tiktok_photo_post_with_one_photo() -> None:
    sent, shown = run("https://www.tiktok.com/@nat.k/photo/1", gallery_dl=post("p", "One frame"))
    assert sent == [("photo", AUTHOR, [TEXT, OPEN])]
    assert shown == ["<b>@nat.k</b>\n\nOne frame"]


def test_tiktok_photo_post_with_many_photos() -> None:
    sent, _ = run("https://www.tiktok.com/@nat.k/photo/1", gallery_dl=post("pppp", "Slides"))
    assert sent == [("album", "pppp"), ("text", AUTHOR, [TEXT, OPEN])]


def test_tiktok_short_link_to_a_photo_post() -> None:
    # yt-dlp finds only the sound of a photo post, so gallery-dl takes it
    sent, _ = run("https://vt.tiktok.com/ZS1/", ytdlp=fails(fetch.NoVideo), gallery_dl=post("ppp", "Slides"))
    assert sent == [("album", "ppp"), ("text", AUTHOR, [TEXT, OPEN])]


def test_tiktok_photo_post_with_nothing_to_send() -> None:
    sent, _ = run("https://www.tiktok.com/@nat.k/photo/1", gallery_dl=fails())
    assert sent == [("text", ui.FAILED, [OPEN])]


# Threads: the text is the post, so it comes right away, without a Text button


def test_threads_text_only() -> None:
    sent, shown = run("https://www.threads.com/@nat.k/post/T1", thread=post("", CAPTION))
    assert sent == [("text", CAPTION_HTML, [OPEN])]
    assert shown == []


def test_threads_text_with_a_photo() -> None:
    sent, _ = run("https://www.threads.com/@nat.k/post/T1", thread=post("p", CAPTION))
    assert sent == [("photo", CAPTION_HTML, [OPEN])]


def test_threads_text_with_a_video() -> None:
    sent, _ = run("https://www.threads.com/@nat.k/post/T1", thread=post("v", CAPTION))
    assert sent == [("video", CAPTION_HTML, [OPEN])]


def test_threads_video_without_text() -> None:
    sent, _ = run("https://www.threads.com/@nat.k/post/T1", thread=post("v"))
    assert sent == [("video", AUTHOR, [OPEN])]


def test_threads_text_with_a_carousel() -> None:
    sent, _ = run("https://www.threads.com/@nat.k/post/T1", thread=post("vpp", CAPTION))
    assert sent == [("album", "vpp"), ("text", CAPTION_HTML, [OPEN])]


def test_threads_long_text_with_a_photo_goes_under_it() -> None:
    long = " ".join(["word"] * 300)  # over a caption's 1024, under a message's 4096
    sent, _ = run("https://www.threads.com/@nat.k/post/T1", thread=post("p", long))
    assert [s[0] for s in sent] == ["photo", "text"]
    assert sent[0][1] is None
    assert sent[1][1] == f"{AUTHOR}\n\n{long}"


def test_threads_share_link() -> None:
    sent, _ = run(
        "https://www.threads.com/share/Q1",
        thread=post("", "Hi"),
        leads_to="https://www.threads.com/@nat.k/post/T1",
    )
    assert sent == [("text", "<b>@nat.k</b>\n\nHi", [OPEN])]


# YouTube Shorts


def test_youtube_short_with_a_title() -> None:
    sent, shown = run("https://www.youtube.com/shorts/Abc123_-xyZ", ytdlp=video("A title", author="nat.k"))
    assert sent == [("video", None, [TEXT, OPEN])]
    assert shown == ["<b>@nat.k</b>\n\nA title"]


def test_youtube_short_without_text() -> None:
    assert run("https://youtube.com/shorts/Abc123_-xyZ?si=x", ytdlp=video())[0] == [("video", None, [OPEN])]


# Texts, the same everywhere


def plain(page: str) -> str:
    return page.replace("<b>", "").replace("</b>", "")


def test_a_text_over_a_message_comes_in_several() -> None:
    paragraphs = [f"Paragraph {n}. " + "word " * 150 for n in range(12)]
    text = "\n\n".join(p.strip() for p in paragraphs)
    _, shown = run("https://www.instagram.com/reel/R1/", ytdlp=video(text))
    assert len(shown) == 3
    assert all(ui.length(plain(page)) <= ui.TEXT_LIMIT for page in shown)
    assert shown[0].startswith("<b>@nat.k</b>\n\nParagraph 0.")
    # split where a paragraph ends, and nothing is lost
    assert all(page.split("\n\n")[-1].endswith("word") for page in shown)
    assert "\n\n".join(shown) == f"<b>@nat.k</b>\n\n{text}"


def test_a_long_text_without_breaks_is_split_between_words_or_anywhere() -> None:
    _, shown = run("https://www.instagram.com/reel/R1/", ytdlp=video("é" * 5000))
    assert len(shown) == 2
    assert plain(shown[0]).replace("@nat.k\n\n", "") + shown[1] == "é" * 5000


def test_emoji_are_not_split_between_messages() -> None:
    _, shown = run("https://www.instagram.com/reel/R1/", ytdlp=video("🌊" * 3000))
    assert all(ui.length(plain(page)) <= ui.TEXT_LIMIT for page in shown)
    assert "".join(plain(page).replace("@nat.k\n\n", "") for page in shown) == "🌊" * 3000


def test_a_long_threads_post_puts_the_button_under_the_last_part() -> None:
    sent, _ = run("https://www.threads.com/@nat.k/post/T1", thread=post("pp", "word " * 1500))
    assert [s[0] for s in sent] == ["album", "text", "text"]
    assert sent[1][2] == [] and sent[2][2] == [OPEN]


def test_markup_in_a_text_is_shown_as_typed() -> None:
    _, shown = run("https://www.tiktok.com/@nat.k/video/1", ytdlp=video('<b>not bold</b> & "quotes"'))
    assert shown == ["<b>@nat.k</b>\n\n&lt;b&gt;not bold&lt;/b&gt; &amp; &quot;quotes&quot;"]


def test_a_text_without_an_author() -> None:
    _, shown = run("https://www.instagram.com/reel/R1/", ytdlp=video("Just words", author=""))
    assert shown == ["Just words"]


# The signature: under every photo and video, so a forwarded one leads back to the bot

BOT = "save_with_nat_bot"
SIGN = "Saved by @save_with_nat_bot"


def test_a_video_is_signed() -> None:
    sent, shown = run("https://www.instagram.com/reel/R1/", ytdlp=video(CAPTION), username=BOT)
    assert sent == [("video", SIGN, [TEXT, OPEN])]
    assert shown == [CAPTION_HTML]  # the caption itself stays clean


def test_a_photo_is_signed_under_its_author() -> None:
    sent, _ = run("https://www.tiktok.com/@nat.k/photo/1", gallery_dl=post("p", "One frame"), username=BOT)
    assert sent == [("photo", f"{AUTHOR}\n\n{SIGN}", [TEXT, OPEN])]


def test_an_album_is_signed_once_under_its_first_item() -> None:
    sent, _ = run(
        "https://www.instagram.com/p/P1/",
        ytdlp=fails(),
        gallery_dl=post("p" * 12),
        cookies=Path("c.txt"),
        username=BOT,
    )
    assert sent == [("album", "p" * 10, SIGN), ("album", "pp"), ("text", AUTHOR, [OPEN])]


def test_a_threads_post_is_signed_under_its_text() -> None:
    sent, _ = run("https://www.threads.com/@nat.k/post/T1", thread=post("p", CAPTION), username=BOT)
    assert sent == [("photo", f"{CAPTION_HTML}\n\n{SIGN}", [OPEN])]


def test_a_text_that_only_fits_without_the_signature_goes_below() -> None:
    text = "w" * (ui.CAPTION_LIMIT - len("@nat.k") - 2 - 5)  # fits a caption, but not with the signature
    sent, _ = run("https://www.threads.com/@nat.k/post/T1", thread=post("p", text), username=BOT)
    assert sent[0] == ("photo", SIGN, [])
    assert sent[1][0] == "text" and sent[1][2] == [OPEN]


def test_a_text_only_post_is_not_signed() -> None:
    sent, _ = run("https://www.threads.com/@nat.k/post/T1", thread=post("", "Hi"), username=BOT)
    assert sent == [("text", "<b>@nat.k</b>\n\nHi", [OPEN])]
