"""Texts and keyboards.

Copy rules, shared with Stick with Nat: every message, heading, button and sentence starts with a
capital letter, and names keep theirs (Telegram, Instagram, TikTok, I); no trailing period on short
lines, paragraphs, captions and notifications (periods may still separate sentences inside a
paragraph); no punctuation in buttons; every button starts with an emoji icon; ♡ is the bot's mark;
in prose, emoji only when functional; natural humour, never forced.
"""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

WELCOME = (
    "♡ <b>Save with Nat</b>\n\n"
    "Send a link to an Instagram reel or a TikTok video, and I'll send the video back\n\n"
    "For the ones worth keeping"
)
HELP = (
    "Paste a link, or share it to me straight from the app. The video comes back in the best "
    "quality Telegram plays everywhere, with no watermark added and no ads\n\n"
    "Public reels and TikTok videos work today. Photos, carousels and Threads are on the way"
)
NO_LINK = "Send a link to an Instagram reel or a TikTok video"
NOT_YET = "I can only save videos for now: reels, video posts and TikTok videos. Photos are on the way"
NO_VIDEO = "There's no video in this post. Photos are on the way"
FAILED = "Couldn't get this one. It may be private, removed or not available in my region"
TOO_LARGE = "This video is larger than Telegram lets me send"
NOT_SENT = "Telegram didn't take this video. Try again in a moment"
BUSY = "Still on your earlier links. Send this one once they're in"
PRIVATE = "This bot is private, sorry"
ERROR = "Something went wrong on my side. Try again in a moment"


def original_kb(url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔗 Original", url=url)]])
