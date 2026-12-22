"""Threads posts: text, photos and videos, read from the post's public embed page.

The embed page is what Threads serves for oEmbed, to show a post on other sites. Unlike the post page, it
carries the full text and every photo and video of a carousel, in full size, without signing in.
"""

from __future__ import annotations

import asyncio
import contextlib
import html
from html.parser import HTMLParser
from http.cookiejar import LoadError, MozillaCookieJar
from pathlib import Path

import aiohttp
from yarl import URL

from .fetch import FetchError, http_only, probe, read_page
from .links import Link
from .post import Media, Post

TIMEOUT = aiohttp.ClientTimeout(total=90, sock_read=30)
PHOTO_LIMIT = 10 * 1024 * 1024  # Telegram takes photos up to 10 MB
MAX_ITEMS = 100  # a post of more comes in its first hundred, ten to an album
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class EmbedParser(HTMLParser):
    """Collects the post's text, the photos and videos inside its media containers, and an attached link.

    The author's avatar sits outside them, so it is left out."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, str]] = []  # (tag, class) of open elements
        self.text: list[str] = []
        self.media: list[Media] = []
        self.attached = ""

    def inside(self, word: str) -> bool:
        return any(word in cls for _, cls in self.stack)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or "" for key, value in attrs}
        if tag == "br" and self.inside("BodyTextContainer"):
            self.text.append("\n")
        if tag == "a" and not self.attached and self.inside("LinkAttachment"):
            self.attached = values.get("href", "")
        if self.inside("Media"):
            if tag == "source" and values.get("src"):
                self.media.append(Media("video", values["src"]))
            elif tag == "img" and values.get("src"):
                self.media.append(Media("photo", values["src"]))
        if tag not in VOID:
            self.stack.append((tag, values.get("class", "")))

    def handle_endtag(self, tag: str) -> None:
        # unclosed elements are closed along with their parent
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if self.inside("BodyTextContainer"):
            self.text.append(data)


def parse_embed(page: str, author: str) -> Post:
    parser = EmbedParser()
    parser.feed(page)
    text = html.unescape("".join(parser.text)).strip()
    seen: set[str] = set()
    media = []
    for item in parser.media:
        if item.url not in seen:  # a video may list the same file twice
            seen.add(item.url)
            media.append(item)
    return Post(author, text, media[:MAX_ITEMS], parser.attached)


async def fetch_post(
    link: Link, directory: Path, max_bytes: int, proxy: str | None = None, cookies: Path | None = None
) -> Post:
    """The post with its media downloaded into an empty directory, which the caller removes afterwards.

    Without signing in first. Some posts Threads shows only to a signed-in visitor: with cookies, those
    are asked for again as the account behind them."""
    author = link.url.split("/@", 1)[1].split("/", 1)[0]
    async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
        try:
            post = await read_embed(session, link, author, proxy)
        except FetchError:
            if not cookies:
                raise
            post = await read_embed(
                session, link, author, proxy, await asyncio.to_thread(cookie_header, cookies)
            )
        results = await asyncio.gather(
            *(
                download(session, item, directory / f"{n}", max_bytes, proxy)
                for n, item in enumerate(post.media)
            ),
            return_exceptions=True,
        )
    # a file that failed or is too large is left out; the rest of the post still comes through
    post.media = [item for item, result in zip(post.media, results, strict=True) if result is True]
    for item in post.media:
        if item.kind == "video":
            item.width, item.height, item.duration = await probe(item.path)
    return post


async def read_embed(
    session: aiohttp.ClientSession, link: Link, author: str, proxy: str | None, cookie: str | None = None
) -> Post:
    # the cookies go with this one request only, never to the servers the photos and videos come from
    headers = {"Cookie": cookie} if cookie else None
    try:
        async with session.get(link.url + "/embed", proxy=http_only(proxy), headers=headers) as response:
            if response.status != 200:
                raise FetchError(f"{link.url}: embed page answered {response.status}")
            page = await read_page(response, 5_000_000)
    except (aiohttp.ClientError, TimeoutError) as exc:
        raise FetchError(f"Could not open {link.url}: {exc}") from None
    post = parse_embed(page, author)
    if not post.text and not post.media and not post.attached:
        signed_in = " signed in" if cookie else ""
        raise FetchError(f"{link.url}: nothing in the embed page{signed_in}")
    return post


def cookie_header(path: Path) -> str:
    """The threads.com cookies of a cookies.txt export, as one Cookie header."""
    jar = MozillaCookieJar(path)
    try:
        jar.load(ignore_discard=True, ignore_expires=True)
    except (OSError, LoadError) as exc:
        raise FetchError(f"Could not read {path}: {exc}") from None
    return "; ".join(f"{c.name}={c.value}" for c in jar if c.domain.lstrip(".").endswith("threads.com"))


async def download(
    session: aiohttp.ClientSession, item: Media, stem: Path, max_bytes: int, proxy: str | None
) -> bool:
    limit = max_bytes if item.kind == "video" else PHOTO_LIMIT
    path = stem.with_suffix(".mp4" if item.kind == "video" else ".jpg")
    size = 0
    try:
        # signed CDN links break if aiohttp re-encodes their query, so they go out exactly as given
        async with session.get(URL(item.url, encoded=True), proxy=http_only(proxy)) as response:
            if response.status != 200:
                return False
            with path.open("wb") as file:
                async for chunk in response.content.iter_chunked(1 << 16):
                    size += len(chunk)
                    if size > limit:
                        raise FetchError("too large")
                    file.write(chunk)
    except (aiohttp.ClientError, TimeoutError, FetchError, OSError):
        with contextlib.suppress(OSError):
            path.unlink()
        return False
    item.path = path
    return size > 0
