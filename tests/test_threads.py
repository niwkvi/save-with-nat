"""Reading a Threads post from its embed page, and downloading its media."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from save_bot import threads
from save_bot.links import Link

# the shape of a real embed page, with made-up content: an avatar outside the media, a carousel inside
PAGE = """<!DOCTYPE html><html><body>
<div class="Header"><img class="img" alt="nat.k" src="https://cdn.example/avatar.jpg" width="36"></div>
<div class="BodyContainerNoThreadLine"><span class="BodyTextContainer">First line &amp; more<br>second line
<a href="https://example.com">a link</a></span></div>
<div class="MediaScrollContainerFull MediaScrollContainer">
  <div class="MediaContainer"><video height="300"><source src="https://cdn.example/clip.mp4?a=1&amp;oh=x%3D">
  <source src="https://cdn.example/clip.mp4?a=1&amp;oh=x%3D"></video></div>
  <div class="MediaScrollImageContainer"><img class="img" src="https://cdn.example/photo.jpg"></div>
  <div class="MediaScrollImageContainer"><p>unclosed <img class="img" src="https://cdn.example/photo2.jpg"></div>
</div>
<div class="Footer"><img src="https://cdn.example/logo.png"></div>
</body></html>"""


def test_parses_text_and_media_in_order() -> None:
    post = threads.parse_embed(PAGE, "nat.k")
    assert post.text == "First line & more\nsecond line\na link"
    assert [(m.kind, m.url) for m in post.media] == [
        ("video", "https://cdn.example/clip.mp4?a=1&oh=x%3D"),  # listed twice, kept once
        ("photo", "https://cdn.example/photo.jpg"),
        ("photo", "https://cdn.example/photo2.jpg"),
    ]


def test_a_text_only_post() -> None:
    post = threads.parse_embed('<span class="BodyTextContainer">Just words</span>', "nat.k")
    assert (post.text, post.media) == ("Just words", [])


class Response:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self.content = self
        self.body = body

    async def iter_chunked(self, size: int):
        for start in range(0, len(self.body), size):
            yield self.body[start : start + size]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_) -> None:
        return None


class Session:
    """Serves the embed page and media by URL, and records what was asked for."""

    def __init__(self, files: dict[str, Response]) -> None:
        self.files = files
        self.asked: list[str] = []

    def __call__(self, *_, **__):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_) -> None:
        return None

    def get(self, url, **_):
        self.asked.append(str(url))
        return self.files.get(str(url), Response(404, b""))


def test_fetch_post_downloads_media_and_skips_what_fails(tmp_path: Path) -> None:
    link = Link("threads", "https://www.threads.com/@nat.k/post/DhPost_1")
    session = Session(
        {
            link.url + "/embed": Response(200, PAGE.encode()),
            "https://cdn.example/clip.mp4?a=1&oh=x%3D": Response(200, b"v" * 300),
            "https://cdn.example/photo.jpg": Response(200, b"p" * 20),
            # photo2 is missing: the rest of the post still comes through
        }
    )
    probe = AsyncMock(return_value=(720, 1280, 39))
    with patch("save_bot.threads.aiohttp.ClientSession", session), patch.object(threads, "probe", probe):
        post = asyncio.run(threads.fetch_post(link, tmp_path, max_bytes=1000))
    assert post.author == "nat.k"
    assert [(m.kind, m.path.stat().st_size) for m in post.media] == [("video", 300), ("photo", 20)]
    assert (post.media[0].width, post.media[0].height, post.media[0].duration) == (720, 1280, 39)
    # the signed link went out exactly as written, %3D included
    assert "https://cdn.example/clip.mp4?a=1&oh=x%3D" in session.asked


def test_media_over_the_limit_is_left_out(tmp_path: Path) -> None:
    link = Link("threads", "https://www.threads.com/@nat.k/post/DhPost_1")
    page = '<span class="BodyTextContainer">Hi</span><div class="Media"><source src="https://cdn.example/big.mp4"></div>'
    session = Session(
        {
            link.url + "/embed": Response(200, page.encode()),
            "https://cdn.example/big.mp4": Response(200, b"v" * 5000),
        }
    )
    with patch("save_bot.threads.aiohttp.ClientSession", session):
        post = asyncio.run(threads.fetch_post(link, tmp_path, max_bytes=1000))
    assert post.media == []
    assert post.text == "Hi"
    assert list(tmp_path.iterdir()) == []
