"""What a link turns into when it is more than one video: a post with text, photos and videos."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

PHOTO_TYPES = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_TYPES = {".mp4", ".mov", ".m4v"}


@dataclass
class Media:
    kind: Literal["photo", "video"]
    url: str
    path: Path | None = None
    width: int | None = None
    height: int | None = None
    duration: int | None = None


@dataclass
class Post:
    author: str
    text: str
    media: list[Media] = field(default_factory=list)
    attached: str = ""  # a link Threads shows as a card under the text, such as an Instagram reel
