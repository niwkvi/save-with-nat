"""Find a supported link in a message and reduce it to its canonical form, without tracking."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal
from urllib.parse import parse_qs, urlsplit

Platform = Literal["instagram", "tiktok", "threads"]

# applink is what the website's "open in the app" button leads to
INSTAGRAM_HOSTS = {"instagram.com", "www.instagram.com", "m.instagram.com", "applink.instagram.com"}
TIKTOK_HOSTS = {"tiktok.com", "www.tiktok.com", "m.tiktok.com"}
TIKTOK_SHORT_HOSTS = {"vm.tiktok.com", "vt.tiktok.com"}
THREADS_HOSTS = {"threads.com", "www.threads.com", "threads.net", "www.threads.net"}

URL = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
# links from the app's share sheet hide the post behind a token and redirect to it
INSTAGRAM_SHARE = re.compile(r"/share/(?:(reels?|p)/)?([A-Za-z0-9_-]+)/?")
# a username may come first in links shared from a profile: instagram.com/name/reel/ID
INSTAGRAM_POST = re.compile(r"(?:/[A-Za-z0-9._]+)?/(reels?|p|tv)/([A-Za-z0-9_-]+)/?")
TIKTOK_VIDEO = re.compile(r"/@([A-Za-z0-9._-]+)/video/([0-9]+)/?|/v/([0-9]+)(?:\.html)?/?")
TIKTOK_PHOTO = re.compile(r"/@([A-Za-z0-9._-]+)/photo/([0-9]+)/?")
TIKTOK_SHARE = re.compile(r"/t/([A-Za-z0-9]+)/?")
TIKTOK_SHORT = re.compile(r"/([A-Za-z0-9]+)/?")
THREADS_POST = re.compile(r"/@([A-Za-z0-9._]+)/post/([A-Za-z0-9_-]+)(?:/media)?/?")
# share links from the app, and old short links: both redirect to the post
THREADS_SHARE = re.compile(r"/(share|t)/([A-Za-z0-9_-]+)/?")


# links passed on from search results and other apps carry the real one in a parameter
REDIRECTS = {
    "l.instagram.com": "u",
    "l.threads.com": "u",
    "l.threads.net": "u",
    "l.facebook.com": "u",
    "lm.facebook.com": "u",
}
GOOGLE = re.compile(r"(?:www\.)?google\.[a-z]{2,3}(?:\.[a-z]{2})?")


@dataclass(frozen=True)
class Link:
    platform: Platform
    url: str
    share: bool = False  # a share link: it has to be followed to the post before downloading


class Unsupported(ValueError):
    """A link to a supported site, of a kind the bot can't save yet, such as a TikTok photo post."""


def canonical(raw: str) -> Link | None:
    """The canonical link for one URL, or None when it isn't a supported site at all."""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https"):
        return None
    # the whole authority, so ports, userinfo and lookalike hosts never match
    host, path = parts.netloc.lower(), parts.path
    if host in INSTAGRAM_HOSTS:
        if match := INSTAGRAM_SHARE.fullmatch(path):
            kind = "reel/" if (match[1] or "").startswith("reel") else f"{match[1]}/" if match[1] else ""
            return Link("instagram", f"https://www.instagram.com/share/{kind}{match[2]}/", share=True)
        if match := INSTAGRAM_POST.fullmatch(path):
            kind = "reel" if match[1].startswith("reel") else match[1]
            return Link("instagram", f"https://www.instagram.com/{kind}/{match[2]}/")
        raise Unsupported(raw)
    if host in TIKTOK_HOSTS:
        if match := TIKTOK_VIDEO.fullmatch(path):
            user = match[1] or ""  # old /v/ID.html links have none, and TikTok only needs the id
            return Link("tiktok", f"https://www.tiktok.com/@{user}/video/{match[2] or match[3]}")
        if match := TIKTOK_PHOTO.fullmatch(path):
            return Link("tiktok", f"https://www.tiktok.com/@{match[1]}/photo/{match[2]}")
        if match := TIKTOK_SHARE.fullmatch(path):
            return Link("tiktok", f"https://www.tiktok.com/t/{match[1]}/")
        raise Unsupported(raw)
    if host in THREADS_HOSTS:
        if match := THREADS_POST.fullmatch(path):
            return Link("threads", f"https://www.threads.com/@{match[1]}/post/{match[2]}")
        if match := THREADS_SHARE.fullmatch(path):
            return Link("threads", f"https://www.threads.com/{match[1]}/{match[2]}", share=True)
        raise Unsupported(raw)
    if host in TIKTOK_SHORT_HOSTS:
        if match := TIKTOK_SHORT.fullmatch(path):
            return Link("tiktok", f"https://{host}/{match[1]}/")
        raise Unsupported(raw)
    return None


def unwrap(raw: str) -> str:
    """The link inside a redirect from Google or another app, decoded, or the link itself."""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw
    host, query = parts.netloc.lower(), parse_qs(parts.query)
    if host in REDIRECTS:
        key = REDIRECTS[host]
    elif GOOGLE.fullmatch(host) and parts.path == "/url":
        key = "url" if "url" in query else "q"
    else:
        return raw
    return query.get(key, [raw])[0]


def find_links(text: str, hidden: Iterable[tuple[int, str]] = ()) -> list[Link]:
    """Every supported link in a message, in the order they come, each once. Shared links often come
    with words around them, and a forwarded message can carry several.

    hidden: links put behind words, which the text doesn't show, with their place in it as Telegram
    counts it (in UTF-16 code units). Raises Unsupported when the message has links to these sites, but
    none the bot can save.
    """
    shown = [(utf16_length(text[: match.start()]), match.group()) for match in URL.finditer(text[:4096])]
    links: list[Link] = []
    unsupported = None
    for _, raw in sorted([*shown, *hidden], key=lambda item: item[0]):
        try:
            link = canonical(unwrap(raw.rstrip(".,!?)]}»")))
        except Unsupported as exc:
            unsupported = unsupported or exc
            continue
        if link and link not in links:
            links.append(link)
    if unsupported and not links:
        raise unsupported
    return links


def find_link(text: str) -> Link | None:
    """The first supported link in the text, or None. Raises Unsupported like find_links."""
    links = find_links(text)
    return links[0] if links else None


def utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2
