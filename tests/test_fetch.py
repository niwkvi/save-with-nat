"""The download step, with yt-dlp replaced by a stand-in that writes what it would have."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from save_bot import fetch
from save_bot.links import Link

REEL = Link("instagram", "https://www.instagram.com/reel/Example123/")
TIKTOK = Link("tiktok", "https://www.tiktok.com/@nat/video/1")
LIMIT = 1000


def fake_ytdlp(info: dict, video: int | None):
    """A process that leaves an info file and, if given a size, a video of that many bytes."""

    async def spawn(*args, cwd, **_):
        directory = Path(cwd)
        (directory / "video.info.json").write_text(json.dumps(info))
        if video is not None:
            (directory / "video.mp4").write_bytes(b"\0" * video)
        process = AsyncMock()
        process.communicate.return_value = (b"", b"ERROR: [Instagram] Example123: something broke")
        process.returncode = 0 if video is not None else 1
        spawn.args = args
        return process

    return spawn


def run(link: Link, tmp_path: Path, spawn, **kwargs) -> fetch.Video:
    probe = AsyncMock(return_value=(720, 1280, 12))
    with (
        patch("save_bot.fetch.asyncio.create_subprocess_exec", side_effect=spawn),
        patch.object(fetch, "probe", probe),
    ):
        return asyncio.run(fetch.fetch_video(link, tmp_path, LIMIT, **kwargs))


SHORT = Link("youtube", "https://www.youtube.com/shorts/Abc123_-xyZ")


@pytest.mark.parametrize(
    ("link", "extractors"), [(REEL, "instagram"), (TIKTOK, "tiktok,vm.tiktok"), (SHORT, "youtube")]
)
def test_returns_the_video_with_its_shape(tmp_path: Path, link: Link, extractors: str) -> None:
    spawn = fake_ytdlp({"vcodec": "avc1", "width": None}, video=500)
    video = run(link, tmp_path, spawn)
    assert video == fetch.Video(tmp_path / "video.mp4", 720, 1280, 12)
    args = spawn.args
    # only the platform's own extractors, and the link can't be read as an option
    assert args[args.index("--use-extractors") + 1] == extractors
    assert args[-2:] == ("--", link.url)
    assert args[args.index("--max-filesize") + 1] == str(LIMIT)


def signed_in_only(calls: list[tuple]):
    """yt-dlp that finds the video only with cookies, as with posts Instagram hides from visitors."""

    async def spawn(*args, cwd, **_):
        calls.append(args)
        directory = Path(cwd)
        if "--cookies" in args:
            (directory / "video.info.json").write_text(json.dumps({"vcodec": "avc1"}))
            (directory / "video.mp4").write_bytes(b"\0" * 10)
        process = AsyncMock()
        process.communicate.return_value = (b"", b"ERROR: [Instagram] Example123: empty media response")
        process.returncode = 0
        return process

    return spawn


def test_tries_without_cookies_first_then_signs_in(tmp_path: Path) -> None:
    jar = tmp_path / "jar.txt"
    jar.write_text("# Netscape HTTP Cookie File\n")
    work = tmp_path / "work"
    work.mkdir()
    calls: list[tuple] = []
    video = run(REEL, work, signed_in_only(calls), cookies=jar, proxy="socks5h://localhost:1080")
    anonymous, signed_in = calls
    assert "--cookies" not in anonymous
    # a private copy in a fresh folder: yt-dlp writes the jar back, and parallel downloads must not share it
    copy = Path(signed_in[signed_in.index("--cookies") + 1])
    assert copy.parent.parent == work and copy.name == "cookies.txt"
    assert video.path.parent == copy.parent
    for args in calls:
        assert args[args.index("--proxy") + 1] == "socks5h://localhost:1080"


def test_without_cookies_a_refusal_is_final(tmp_path: Path) -> None:
    calls: list[tuple] = []
    with pytest.raises(fetch.FetchError):
        run(REEL, tmp_path, signed_in_only(calls))
    assert len(calls) == 1


def test_a_photo_post_is_not_a_video(tmp_path: Path) -> None:
    # yt-dlp takes only the sound of a TikTok photo post
    with pytest.raises(fetch.NoVideo):
        run(TIKTOK, tmp_path, fake_ytdlp({"vcodec": "none", "acodec": "mp3"}, video=10))


def test_too_large(tmp_path: Path) -> None:
    with pytest.raises(fetch.TooLarge):
        run(REEL, tmp_path, fake_ytdlp({"vcodec": "avc1"}, video=LIMIT + 1))


def test_skipped_by_max_filesize_is_too_large(tmp_path: Path) -> None:
    info = {"requested_formats": [{"filesize": LIMIT}, {"filesize_approx": 10}]}
    with pytest.raises(fetch.TooLarge):
        run(REEL, tmp_path, fake_ytdlp(info, video=None))


def test_nothing_downloaded(tmp_path: Path) -> None:
    with pytest.raises(fetch.FetchError) as error:
        run(REEL, tmp_path, fake_ytdlp({}, video=None))
    assert type(error.value) is fetch.FetchError


def test_cancelling_kills_the_whole_process_group(tmp_path: Path) -> None:
    async def scenario() -> None:
        started = asyncio.Event()

        async def hang():
            started.set()
            await asyncio.sleep(100)

        process = AsyncMock(pid=54321)
        process.communicate.side_effect = hang
        with (
            patch("save_bot.fetch.asyncio.create_subprocess_exec", AsyncMock(return_value=process)),
            patch("save_bot.fetch.os.killpg") as kill,
        ):
            task = asyncio.create_task(fetch.fetch_video(REEL, tmp_path, LIMIT))
            await started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            kill.assert_called_once()
            assert kill.call_args.args[0] == 54321

    asyncio.run(scenario())


def test_probe_reads_shape_and_duration(tmp_path: Path) -> None:
    stderr = (
        b"  Duration: 00:01:02.60, start: 0.000000, bitrate: 1000 kb/s\n"
        b"  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p, 720x1280, 30 fps\n"
    )
    process = AsyncMock()
    process.communicate.return_value = (b"", stderr)
    with patch("save_bot.fetch.asyncio.create_subprocess_exec", AsyncMock(return_value=process)):
        assert asyncio.run(fetch.probe(tmp_path / "video.mp4")) == (720, 1280, 63)


def test_share_links_are_followed_to_the_post() -> None:
    share = Link("instagram", "https://www.instagram.com/share/reel/BAtoken/", share=True)
    response = AsyncMock(url="https://www.instagram.com/reel/Example123/?igsh=x")
    response.content = FakeContent(b"<html></html>")
    with patch("save_bot.fetch.aiohttp.ClientSession", FakeSession(response)):
        assert asyncio.run(fetch.resolve(share)) == REEL


def test_share_link_found_in_the_page() -> None:
    share = Link("instagram", "https://www.instagram.com/share/BAtoken/", share=True)
    response = AsyncMock(url=share.url)
    response.content = FakeContent(
        b'<link rel="canonical" href="https://www.instagram.com/reel/Example123/">'
    )
    with patch("save_bot.fetch.aiohttp.ClientSession", FakeSession(response)):
        assert asyncio.run(fetch.resolve(share)) == REEL


class FakeSession:
    """aiohttp.ClientSession for one response: the session and the request are both context managers."""

    def __init__(self, response) -> None:
        self.response = response

    def __call__(self, *_, **__):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_) -> None:
        return None

    def get(self, *_, **__):
        outer = self

        class Request:
            async def __aenter__(self):
                return outer.response

            async def __aexit__(self, *_) -> None:
                return None

        return Request()


def test_only_http_proxies_reach_aiohttp() -> None:
    assert fetch.http_only("http://proxy:3128") == "http://proxy:3128"
    assert fetch.http_only("socks5h://127.0.0.1:1080") is None
    assert fetch.http_only(None) is None


def test_share_links_of_threads_lead_to_the_post() -> None:
    share = Link("threads", "https://www.threads.com/share/QtOken", share=True)
    response = AsyncMock(url="https://www.threads.com/@nat.k/post/DhPost_1?xmt=tracking&slof=1")
    response.content = FakeContent(b"")
    with patch("save_bot.fetch.aiohttp.ClientSession", FakeSession(response)):
        assert asyncio.run(fetch.resolve(share)) == Link(
            "threads", "https://www.threads.com/@nat.k/post/DhPost_1"
        )


class FakeContent:
    def __init__(self, body: bytes, chunk: int = 7) -> None:
        self.body, self.chunk = body, chunk

    async def iter_chunked(self, _size: int):
        for start in range(0, len(self.body), self.chunk):
            yield self.body[start : start + self.chunk]


def test_read_page_reads_past_the_first_chunk() -> None:
    # aiohttp's content.read(n) stops at what has arrived, which once cut the Threads page short
    response = AsyncMock(content=FakeContent(b"x" * 100 + b"<end>"))
    assert asyncio.run(fetch.read_page(response, 1000)).endswith("<end>")
    assert asyncio.run(fetch.read_page(response, 10)) == "x" * 10


def test_usernames_by_platform() -> None:
    info = {"channel": "Nat K", "uploader": "natk1", "uploader_id": "@nat.k"}
    assert fetch.username("tiktok", info) == "natk1"
    assert fetch.username("youtube", info) == "nat.k"
    assert fetch.username("instagram", {"channel": "nat.k", "uploader": "Nat K"}) == "nat.k"


@pytest.mark.parametrize(
    ("platform", "info", "text"),
    [
        # Instagram and TikTok: the caption is the description, the title only a stand-in
        ("instagram", {"title": "Video by nat.k", "description": " A caption \n#tag "}, "A caption \n#tag"),
        ("tiktok", {"title": "Bedrock! #fyp", "description": "Bedrock! #fyp"}, "Bedrock! #fyp"),
        ("tiktok", {"title": "TikTok video #1"}, ""),
        # a Short: the title is its text, the description adds to it
        ("youtube", {"title": "A title", "description": ""}, "A title"),
        ("youtube", {"title": "A title", "description": "More words"}, "A title\n\nMore words"),
        ("youtube", {"title": "A title", "description": "A title and more"}, "A title and more"),
        ("youtube", {"title": "", "description": "Only words"}, "Only words"),
    ],
)
def test_captions_by_platform(platform: str, info: dict, text: str) -> None:
    assert fetch.caption(platform, info) == text


def test_a_video_carries_its_caption_and_author(tmp_path: Path) -> None:
    info = {"vcodec": "avc1", "title": "A title", "description": "More", "uploader_id": "@nat.k"}
    video = run(SHORT, tmp_path, fake_ytdlp(info, video=500))
    assert (video.text, video.author) == ("A title\n\nMore", "nat.k")


def test_youtube_solves_its_script_challenge_in_quickjs_or_node() -> None:
    youtube = fetch.command(Link("youtube", "https://www.youtube.com/shorts/S1"), 1, None, None)
    runtimes = [youtube[n + 1] for n, arg in enumerate(youtube) if arg == "--js-runtimes"]
    assert runtimes == ["quickjs", "node"]
    assert "--js-runtimes" not in fetch.command(Link("tiktok", "https://vm.tiktok.com/Z/"), 1, None, None)


def test_a_failure_is_logged_with_the_warnings_before_it() -> None:
    stderr = b"WARNING: n challenge solving failed\nnoise\nERROR: Requested format is not available\n"
    assert (
        fetch.reason(stderr, 1)
        == "WARNING: n challenge solving failed | ERROR: Requested format is not available"
    )
    assert fetch.reason(b"", 1) == "1"
