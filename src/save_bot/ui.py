"""Texts and keyboards.

Copy rules: every message, heading, button and sentence starts with a
capital letter, and names keep theirs (Telegram, Instagram, TikTok, I); no trailing period on short
lines, paragraphs, captions and notifications (periods may still separate sentences inside a
paragraph); no punctuation in buttons; every button starts with an emoji icon; no italics;
in prose, emoji only when functional; natural humour, never forced.
"""

from __future__ import annotations

from html import escape
from typing import TYPE_CHECKING

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

if TYPE_CHECKING:
    from .post import Post

WELCOME = (
    "<b>Save with Nat</b>\n\n"
    "Send a link from Instagram, TikTok, Threads or YouTube Shorts and see the post right here"
)
HELP = (
    "<b>How it works</b>\n\n"
    "Send a link, or share a post to me straight from the app. Its videos, photos and text come back "
    "right here, without an account or a VPN\n\n"
    "Under each post, Text shows its caption and Open leads to the original\n\n"
    "<b>What I take</b>\n"
    "Instagram reels, posts and carousels\n"
    "TikTok videos and photo posts\n"
    "Threads posts\n"
    "YouTube Shorts\n\n"
    "Stories and profiles aren't for me"
)
NO_LINK = "Send a link to a post on Instagram, TikTok or Threads, or to a YouTube Short"
NOT_YET = "I can't save this kind of link. Send a post, a reel, a video or a Short"
NO_VIDEO = "There's nothing I can send from this post"
FAILED = "Couldn't get this one. It may be private, removed or not available in my region"
TOO_LARGE = "This video is larger than Telegram lets me send"
NOT_SENT = "Telegram didn't take this one. Try again in a moment"
BUSY = "Still on your earlier links. Send this one once they're in"
PRIVATE = "This bot is private, sorry"
ERROR = "Something went wrong on my side. Try again in a moment"
# a message needs some text: under an album with no caption or author, where it came from
SOURCE = {
    "instagram": "From Instagram",
    "tiktok": "From TikTok",
    "threads": "From Threads",
    "youtube": "From YouTube",
}
TEXT_GONE = "I no longer have this text. Send the link again"


class TextCB(CallbackData, prefix="t"):
    id: int  # a caption kept by the bot; the text itself is too long for callback data


def original_kb(url: str, text_id: int | None = None) -> InlineKeyboardMarkup:
    """A link back to the post, and when it has a caption, a button that shows it."""
    row = [InlineKeyboardButton(text="🔗 Open", url=url)]
    if text_id is not None:
        row.insert(0, InlineKeyboardButton(text="📝 Text", callback_data=TextCB(id=text_id).pack()))
    return InlineKeyboardMarkup(inline_keyboard=[row])


CAPTION_LIMIT = 1024  # Telegram's limits, in characters, for a caption and for a message
TEXT_LIMIT = 4096


def length(text: str) -> int:
    """Telegram counts UTF-16 code units, so an emoji can take two."""
    return len(text.encode("utf-16-le")) // 2


def fits(post: Post, limit: int) -> bool:
    return length(f"@{post.author}\n\n{post.text}") <= limit


def signature(username: str) -> str:
    """Under every photo and video, so whoever gets one forwarded can find the bot."""
    return f"Saved by @{username}" if username else ""


def signed(text: str, sign: str) -> str:
    return "\n\n".join(part for part in (text, sign) if part)


def pages(post: Post, limit: int = TEXT_LIMIT) -> list[str]:
    """The author in bold, then the post's text, in as many messages as it takes.

    A long text is split where a paragraph, a line or a word ends, so nothing is lost."""
    head = f"@{post.author}" if post.author else ""
    room = limit - length(head) - 2 if head else limit
    chunks = split(post.text, room, limit)
    if head:
        chunks[0] = "\n\n".join(part for part in (f"<b>{escape(head)}</b>", escape(chunks[0])) if part)
        return [chunks[0], *map(escape, chunks[1:])]
    return [escape(chunk) for chunk in chunks if chunk]


def split(text: str, first: int, rest: int) -> list[str]:
    """Pieces of the text, the first up to first UTF-16 units, the others up to rest."""
    pieces, room = [], first
    while length(text) > room:
        # the longest start that fits; a half emoji at the end is dropped
        piece = text.encode("utf-16-le")[: room * 2].decode("utf-16-le", errors="ignore")
        for mark in ("\n\n", "\n", " "):
            at = piece.rfind(mark)
            if at > len(piece) // 2:  # a break too early would leave a short message
                piece = piece[:at]
                break
        pieces.append(piece.rstrip())
        text = text[len(piece) :].lstrip()
        room = rest
    return [*pieces, text]
