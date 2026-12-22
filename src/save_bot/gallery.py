"""Photo posts and carousels with gallery-dl: TikTok photo posts, and Instagram posts with cookies.

yt-dlp keeps only the videos of a post; gallery-dl takes every photo too, in full size. It reads TikTok
without signing in, but Instagram only with cookies of a signed-in account.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import sys
import tempfile
from pathlib import Path

from .fetch import FetchError, probe, run_tool
from .post import PHOTO_TYPES, VIDEO_TYPES, Media, Post

logger = logging.getLogger(__name__)

MAX_ITEMS = 100  # a post of more comes in its first hundred, ten to an album
PHOTO_LIMIT = 10 * 1024 * 1024  # Telegram takes photos up to 10 MB


def command(url: str, max_bytes: int, cookies: Path | None, proxy: str | None) -> list[str]:
    args = [
        sys.executable,
        "-m",
        "gallery_dl",
        "--ignore-config",
        "--no-input",
        "--quiet",
        "--retries",
        "2",
        "--directory",
        ".",
        "--filename",
        "{num:>03}.{extension}",
        "--write-metadata",
        "--range",
        f"1-{MAX_ITEMS}",
        "--filesize-max",
        str(max_bytes),
        # the sound of a TikTok photo post isn't wanted, and its videos are yt-dlp's job
        "--option",
        "extractor.tiktok.audio=false",
        "--option",
        "extractor.tiktok.videos=false",
        # Instagram's ready-made file: H.264 with its sound. Otherwise gallery-dl builds the sharpest one
        # from separate streams, which is VP9 and doesn't play on every device
        "--option",
        "extractor.instagram.videos=merged",
    ]
    if cookies:
        args += ["--cookies", str(cookies)]
    if proxy:
        args += ["--proxy", proxy]
    return [*args, "--", url]


async def fetch_gallery(
    url: str, directory: Path, max_bytes: int, cookies: Path | None = None, proxy: str | None = None
) -> Post:
    """Every photo and video of a post, downloaded into a new folder inside the given one."""
    work = Path(await asyncio.to_thread(tempfile.mkdtemp, dir=directory))
    if cookies:
        # a copy per download, as gallery-dl may write the jar back
        cookies = Path(shutil.copy(cookies, work / "cookies.txt"))
    returncode, stderr = await run_tool(command(url, max_bytes, cookies, proxy), work)
    post = await asyncio.to_thread(read_folder, work)
    if not post.media:
        error = stderr.decode(errors="replace").strip().splitlines()
        logger.warning("gallery-dl gave nothing for %s: %s", url, error[-1][:300] if error else returncode)
        raise FetchError(url)
    for item in post.media:
        if item.kind == "video":
            item.width, item.height, item.duration = await probe(item.path)
    return post


def read_folder(work: Path) -> Post:
    """The downloaded files in order, with the text and author from the metadata gallery-dl wrote."""
    media, first = [], {}
    for path in sorted(work.iterdir()):
        suffix = path.suffix.lower()
        if suffix in PHOTO_TYPES and path.stat().st_size <= PHOTO_LIMIT:
            kind = "photo"
        elif suffix in VIDEO_TYPES:
            kind = "video"
        else:
            continue
        meta = read_meta(path.with_name(path.name + ".json"))
        first = first or meta
        media.append(Media(kind, "", path, as_int(meta.get("width")), as_int(meta.get("height"))))
    # TikTok writes desc and user, Instagram description and username
    text = str(first.get("desc") or first.get("description") or "").strip()
    author = str(first.get("user") or first.get("username") or "")
    return Post(author, text, media)


def read_meta(path: Path) -> dict:
    try:
        meta = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}


def as_int(value: object) -> int | None:
    return value if isinstance(value, int) and value > 0 else None
