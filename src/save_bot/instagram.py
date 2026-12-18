"""The last resort for an Instagram photo post without cookies: its public embed page.

Instagram serves it to anyone, for showing a post on other sites, but only with the first photo, at most
584 px wide, and the caption. Better than nothing; cookies give the whole carousel in full size.
"""

from __future__ import annotations

import html
from html.parser import HTMLParser
from pathlib import Path

import aiohttp

from .fetch import FetchError, http_only, read_page
from .links import Link
from .post import Media, Post
from .threads import VOID, download

TIMEOUT = aiohttp.ClientTimeout(total=60, sock_read=20)


class EmbedParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, str]] = []  # (tag, class) of open elements
        self.text: list[str] = []
        self.author = ""
        self.image = ""

    def within(self, name: str) -> bool:
        return any(name in cls.split() for _, cls in self.stack)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or "" for key, value in attrs}
        classes = values.get("class", "")
        if tag == "img" and "EmbeddedMediaImage" in classes.split():
            self.image = largest(values.get("srcset", "")) or values.get("src", "")
        if tag == "br" and self.caption():
            self.text.append("\n")
        if tag not in VOID:
            self.stack.append((tag, classes))

    def handle_endtag(self, tag: str) -> None:
        # unclosed elements are closed along with their parent; a stray end tag changes nothing
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if self.within("CaptionUsername"):
            self.author += data
        elif self.caption():
            self.text.append(data)

    def caption(self) -> bool:
        return (
            self.within("Caption")
            and not self.within("CaptionUsername")
            and not self.within("CaptionComments")
        )


def largest(srcset: str) -> str:
    """The widest picture in a srcset like "a.jpg 320w, b.jpg 640w"."""
    best, best_width = "", 0
    for candidate in srcset.split(","):
        parts = candidate.strip().split()
        if len(parts) == 2 and parts[1].endswith("w") and parts[1][:-1].isdigit():
            width = int(parts[1][:-1])
            if width > best_width:
                best, best_width = parts[0], width
    return best


def parse_embed(page: str) -> Post:
    parser = EmbedParser()
    parser.feed(page)
    text = html.unescape("".join(parser.text)).strip()
    media = [Media("photo", parser.image)] if parser.image else []
    return Post(parser.author.strip(), text, media)


async def fetch_embed(link: Link, directory: Path, proxy: str | None = None) -> Post:
    url = link.url.rstrip("/") + "/embed/captioned/"
    # a browser gets a page built by scripts; a plain HTTP client gets the photo and caption in the HTML
    async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
        try:
            async with session.get(url, proxy=http_only(proxy)) as response:
                if response.status != 200:
                    raise FetchError(f"{url} answered {response.status}")
                page = await read_page(response, 5_000_000)
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise FetchError(f"Could not open {url}: {exc}") from None
        post = parse_embed(page)
        if not post.media:
            raise FetchError(f"{url}: no photo in the embed page")
        if not await download(session, post.media[0], directory / "embed", 10 * 1024 * 1024, proxy):
            raise FetchError(f"{url}: the photo did not download")
    return post
