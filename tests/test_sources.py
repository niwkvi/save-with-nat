"""Which tool reads which link, and the fallbacks between them."""

from __future__ import annotations

import asyncio
import dataclasses
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from save_bot import fetch, gallery, instagram, sources, threads
from save_bot.config import Config
from save_bot.links import Link
from save_bot.post import Post

VIDEO = fetch.Video(Path("video.mp4"), 720, 1280, 5)
GALLERY = Post("nat.k", "from gallery-dl")
EMBED = Post("nat.k", "from the embed page")
THREAD = Post("nat.k", "from threads")


def config(cookies: Path | None = None, proxy: str | None = None, proxy_for: str = "") -> Config:
    return Config(
        "1:x", frozenset(), 1, cookies, proxy, frozenset(proxy_for.split()), None, None, None, False, None
    )


def collect(
    link: Link, tmp_path: Path, video=VIDEO, cookies: Path | None = None, gallery_fails: bool = False
) -> tuple:
    """Run collect with every tool replaced, and return what came out and which tools were asked."""
    fetch_video = (
        AsyncMock(side_effect=video) if isinstance(video, Exception) else AsyncMock(return_value=video)
    )
    tools = {
        "video": fetch_video,
        "gallery": (
            AsyncMock(side_effect=fetch.FetchError("x")) if gallery_fails else AsyncMock(return_value=GALLERY)
        ),
        "embed": AsyncMock(return_value=EMBED),
        "threads": AsyncMock(return_value=THREAD),
    }
    with (
        patch.object(fetch, "resolve", AsyncMock(side_effect=lambda link, proxy=None: link)),
        patch.object(fetch, "fetch_video", tools["video"]),
        patch.object(gallery, "fetch_gallery", tools["gallery"]),
        patch.object(instagram, "fetch_embed", tools["embed"]),
        patch.object(threads, "fetch_post", tools["threads"]),
    ):
        _, found = asyncio.run(sources.collect(link, tmp_path, config(cookies)))
    return found, [name for name, tool in tools.items() if tool.await_count]


REEL = Link("instagram", "https://www.instagram.com/reel/R1/")
POST = Link("instagram", "https://www.instagram.com/p/P1/")
TIKTOK = Link("tiktok", "https://vm.tiktok.com/ZM1/")


def test_videos_go_to_ytdlp(tmp_path: Path) -> None:
    assert collect(REEL, tmp_path) == (VIDEO, ["video"])
    assert collect(TIKTOK, tmp_path) == (VIDEO, ["video"])


def test_threads_and_tiktok_photo_posts_skip_ytdlp(tmp_path: Path) -> None:
    assert collect(Link("threads", "https://www.threads.com/@nat.k/post/T1"), tmp_path) == (
        THREAD,
        ["threads"],
    )
    photo = Link("tiktok", "https://www.tiktok.com/@nat.k/photo/1")
    assert collect(photo, tmp_path) == (GALLERY, ["gallery"])


def test_a_short_tiktok_link_to_a_photo_post(tmp_path: Path) -> None:
    assert collect(TIKTOK, tmp_path, video=fetch.NoVideo("x")) == (GALLERY, ["video", "gallery"])


def test_instagram_photos_without_cookies_come_from_the_embed_page(tmp_path: Path) -> None:
    assert collect(POST, tmp_path, video=fetch.FetchError("x")) == (EMBED, ["video", "embed"])


def test_instagram_photos_with_cookies_come_from_gallery_dl(tmp_path: Path) -> None:
    jar = tmp_path / "cookies.txt"
    assert collect(POST, tmp_path, video=fetch.FetchError("x"), cookies=jar) == (
        GALLERY,
        ["video", "gallery"],
    )


def test_a_refused_reel_is_not_retried_elsewhere(tmp_path: Path) -> None:
    # reels are videos: when yt-dlp, signed in or not, gets nothing, neither would the photo tools
    with pytest.raises(fetch.FetchError):
        collect(REEL, tmp_path, video=fetch.FetchError("x"))


def test_too_large_is_final(tmp_path: Path) -> None:
    with pytest.raises(fetch.TooLarge):
        collect(POST, tmp_path, video=fetch.TooLarge("x"))


def test_the_proxy_is_used_only_for_the_platforms_named() -> None:
    cfg = config(proxy="socks5h://h:1", proxy_for="tiktok")
    assert cfg.proxy_to("tiktok") == "socks5h://h:1"
    assert cfg.proxy_to("instagram") is None


CAROUSEL_VIDEO = fetch.Video(Path("video.mp4"), 720, 1280, 5, items=10)


def test_a_carousel_with_videos_comes_whole_from_gallery_dl(tmp_path: Path) -> None:
    assert collect(POST, tmp_path, CAROUSEL_VIDEO, cookies=Path("c.txt")) == (GALLERY, ["video", "gallery"])


def test_a_carousel_without_cookies_gives_its_video(tmp_path: Path) -> None:
    assert collect(POST, tmp_path, CAROUSEL_VIDEO) == (CAROUSEL_VIDEO, ["video"])


def test_a_carousel_gallery_dl_cannot_read_gives_its_video(tmp_path: Path) -> None:
    found = collect(POST, tmp_path, CAROUSEL_VIDEO, cookies=Path("c.txt"), gallery_fails=True)
    assert found == (CAROUSEL_VIDEO, ["video", "gallery"])


def test_a_tiktok_or_reel_is_never_taken_for_a_carousel(tmp_path: Path) -> None:
    assert collect(REEL, tmp_path, fetch.Video(Path("v.mp4"), 1, 1, 1), cookies=Path("c.txt"))[1] == ["video"]


@pytest.mark.parametrize(
    ("link", "signed"),
    [
        (REEL, "instagram.txt"),
        (TIKTOK, None),
    ],
)
def test_each_platform_signs_in_with_its_own_cookies(tmp_path: Path, link: Link, signed: str | None) -> None:
    settings = config(Path("instagram.txt"))
    fetch_video = AsyncMock(return_value=VIDEO)
    with (
        patch.object(fetch, "resolve", AsyncMock(side_effect=lambda link, proxy=None: link)),
        patch.object(fetch, "fetch_video", fetch_video),
    ):
        asyncio.run(sources.collect(link, tmp_path, settings))
    assert fetch_video.await_args.args[3] == (Path(signed) if signed else None)


SHARE = Link("threads", "https://www.threads.com/share/S1", share=True)
SHARED_POST = Link("threads", "https://www.threads.com/@nat.k/post/T1")


@pytest.mark.parametrize("cookies", [Path("threads.txt"), None])
def test_a_threads_share_link_turned_away_is_tried_again_signed_in(tmp_path: Path, cookies) -> None:
    settings = dataclasses.replace(config(), threads_cookies=cookies)
    resolve = AsyncMock(side_effect=[fetch.FetchError("led to no post"), SHARED_POST])
    with (
        patch.object(fetch, "resolve", resolve),
        patch.object(threads, "cookie_header", return_value="sessionid=1"),
        patch.object(threads, "fetch_post", AsyncMock(return_value=THREAD)),
    ):
        if cookies is None:
            with pytest.raises(fetch.FetchError):
                asyncio.run(sources.collect(SHARE, tmp_path, settings))
            assert resolve.await_count == 1
            return
        assert asyncio.run(sources.collect(SHARE, tmp_path, settings)) == (SHARED_POST, THREAD)
    assert resolve.await_args_list[1].args == (SHARE, None, "sessionid=1")


ATTACHED_REEL = "https://l.facebook.com/l.php?u=https%3A%2F%2Fwww.instagram.com%2Freel%2FR1%2F&h=x"


def collect_thread(tmp_path: Path, text: str, attached: str, video=VIDEO) -> tuple:
    """What a Threads post with an attached link and no media of its own turns into."""
    with patch.object(sys.modules[__name__], "THREAD", Post("nat.k", text, [], attached)):
        post, tools = collect(SHARED_POST, tmp_path, video)
    return post.text, [(item.kind, item.path) for item in post.media], tools


def test_a_reel_attached_to_a_thread_comes_with_its_text(tmp_path: Path) -> None:
    assert collect_thread(tmp_path, "Look", ATTACHED_REEL) == (
        "Look",
        [("video", VIDEO.path)],
        ["video", "threads"],
    )


@pytest.mark.parametrize(
    "attached",
    ["https://example.com/a", "https://www.instagram.com/nat.k/", "https://www.threads.com/@nat.k/post/T2"],
)
def test_other_attached_links_end_the_text(tmp_path: Path, attached: str) -> None:
    assert collect_thread(tmp_path, "Look", attached) == (f"Look\n\n{attached}", [], ["threads"])


def test_an_attached_link_is_unwrapped_from_its_redirect(tmp_path: Path) -> None:
    wrapped = "https://l.threads.com/?u=https%3A%2F%2Fexample.com%2Fa%3Fb%3D1&e=x"
    assert collect_thread(tmp_path, "", wrapped)[0] == "https://example.com/a?b=1"


def test_an_attached_reel_that_fails_leaves_its_link(tmp_path: Path) -> None:
    failed = fetch.TooLarge("x")
    reel = "https://www.instagram.com/reel/R1/"
    assert collect_thread(tmp_path, "Look", ATTACHED_REEL, failed)[:2] == (f"Look\n\n{reel}", [])
