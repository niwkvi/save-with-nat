"""Reading a Threads post from its embed page, and downloading its media."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from save_bot import threads
from save_bot.fetch import FetchError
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


CARD = """<span class="BodyTextContainer">Look</span><div class="LinkAttachmentOuterContainer">
<a href="https://l.facebook.com/l.php?u=https%3A%2F%2Fwww.instagram.com%2Freel%2FR1%2F&amp;h=x">
<img src="https://cdn.example/favicon.webp"></a></div>"""


def test_a_link_attached_as_a_card() -> None:
    post = threads.parse_embed(CARD, "nat.k")
    assert (post.text, post.media) == ("Look", [])
    assert (
        post.attached == "https://l.facebook.com/l.php?u=https%3A%2F%2Fwww.instagram.com%2Freel%2FR1%2F&h=x"
    )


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
        self.cookies: list[str | None] = []

    def __call__(self, *_, **__):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_) -> None:
        return None

    def get(self, url, headers=None, **_):
        """With a Cookie header, the page served under "signed in <url>" comes first."""
        cookie = (headers or {}).get("Cookie")
        self.asked.append(f"signed in {url}" if cookie else str(url))
        self.cookies.append(cookie)
        if cookie and f"signed in {url}" in self.files:
            return self.files[f"signed in {url}"]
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


HIDDEN = '<div class="EmbedError"><span class="ErrorText">Thread not available</span></div>'
POST_URL = "https://www.threads.com/@nat.k/post/DhPost_1"


def jar(tmp_path: Path) -> Path:
    path = tmp_path / "cookies-threads.txt"
    path.write_text(
        "# Netscape HTTP Cookie File\n"
        ".threads.com\tTRUE\t/\tTRUE\t2000000000\tsessionid\tabc%3A1\n"
        ".threads.com\tTRUE\t/\tTRUE\t2000000000\tcsrftoken\txyz\n"
        ".instagram.com\tTRUE\t/\tTRUE\t2000000000\tsessionid\tnot-for-threads\n"
    )
    return path


def fetch_hidden(tmp_path: Path, cookies: Path | None) -> tuple[Session, object]:
    work = tmp_path / "work"
    work.mkdir()
    session = Session(
        {
            POST_URL + "/embed": Response(200, HIDDEN.encode()),
            f"signed in {POST_URL}/embed": Response(200, PAGE.encode()),
            "https://cdn.example/clip.mp4?a=1&oh=x%3D": Response(200, b"v" * 300),
            "https://cdn.example/photo.jpg": Response(200, b"p" * 20),
        }
    )
    link = Link("threads", POST_URL)
    probe = AsyncMock(return_value=(720, 1280, 39))
    with patch("save_bot.threads.aiohttp.ClientSession", session), patch.object(threads, "probe", probe):
        try:
            return session, asyncio.run(threads.fetch_post(link, work, 1000, cookies=cookies))
        except FetchError as exc:
            return session, exc


def test_a_hidden_post_is_asked_for_again_signed_in(tmp_path: Path) -> None:
    session, post = fetch_hidden(tmp_path, jar(tmp_path))
    assert len(post.media) == 2
    # first as a visitor, then signed in, with the threads.com cookies only
    assert session.asked[:2] == [POST_URL + "/embed", f"signed in {POST_URL}/embed"]
    assert session.cookies[1] == "sessionid=abc%3A1; csrftoken=xyz"
    # the photos and videos are fetched without them
    assert session.cookies[2:] == [None, None, None]


def test_a_hidden_post_without_cookies_cannot_be_read(tmp_path: Path) -> None:
    session, result = fetch_hidden(tmp_path, None)
    assert isinstance(result, FetchError)
    assert session.asked == [POST_URL + "/embed"]


def test_a_public_post_never_uses_the_cookies(tmp_path: Path) -> None:
    session = Session({POST_URL + "/embed": Response(200, PAGE.encode())})
    with (
        patch("save_bot.threads.aiohttp.ClientSession", session),
        patch.object(threads, "probe", AsyncMock(return_value=(1, 1, 1))),
    ):
        asyncio.run(threads.fetch_post(Link("threads", POST_URL), tmp_path, 1000, cookies=jar(tmp_path)))
    assert not any(session.cookies)
