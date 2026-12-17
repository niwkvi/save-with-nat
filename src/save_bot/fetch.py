"""Download the video behind a link with yt-dlp, in the best quality Telegram plays everywhere."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import signal
import sys
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import aiohttp

from .links import Link, Unsupported, canonical

logger = logging.getLogger(__name__)

TIMEOUT = 120  # seconds for one download, merging included
# yt-dlp has general extractors too; limiting it to these keeps a crafted link from reaching anywhere else
EXTRACTORS = {"instagram": "instagram", "tiktok": "tiktok,vm.tiktok"}
H264 = "[vcodec~='^(avc|h264)']"
# H.264 with AAC plays inline on every Telegram client, so it wins over a sharper HEVC or VP9.
# Instagram serves video and sound separately in the best quality, TikTok serves them together
FORMAT = f"bv*{H264}+ba[acodec~='^(mp4a|aac)']/b{H264}/bv*+ba/b"


@dataclass(frozen=True)
class Video:
    path: Path
    width: int | None
    height: int | None
    duration: int | None


class FetchError(Exception):
    """The link gave no video: private, removed, region-locked, or the platform refused."""


class NoVideo(FetchError):
    """The post exists but has no video, like a TikTok photo post (yt-dlp then gets only its sound)."""


class TooLarge(FetchError):
    """The video is over the upload limit."""


@cache
def ffmpeg() -> str:
    """ffmpeg merges Instagram's separate video and sound. The system one, or the one bundled in a wheel."""
    if found := shutil.which("ffmpeg"):
        return found
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def command(link: Link, max_bytes: int, cookies: Path | None, proxy: str | None) -> list[str]:
    args = [
        sys.executable,
        "-m",
        "yt_dlp",
        "--ignore-config",
        "--no-plugin-dirs",
        "--use-extractors",
        EXTRACTORS[link.platform],
        "--no-playlist",
        "--socket-timeout",
        "15",
        "--retries",
        "2",
        "--fragment-retries",
        "2",
        "--max-filesize",
        str(max_bytes),
        "--format",
        FORMAT,
        "--merge-output-format",
        "mp4",
        "--remux-video",
        "mp4",
        "--ffmpeg-location",
        ffmpeg(),
        "--write-info-json",
        "--no-write-playlist-metafiles",
        "--no-progress",
        "--quiet",
        "--no-warnings",
        "--output",
        "video.%(ext)s",
    ]
    if cookies:
        args += ["--cookies", str(cookies)]
    if proxy:
        args += ["--proxy", proxy]
    return [*args, "--", link.url]


async def fetch_video(
    link: Link, directory: Path, max_bytes: int, cookies: Path | None = None, proxy: str | None = None
) -> Video:
    """Download into an empty directory, which the caller removes afterwards."""
    link = await resolve(link, proxy)
    if cookies:
        # yt-dlp writes the cookie jar back; a copy per download keeps parallel downloads apart
        cookies = Path(shutil.copy(cookies, directory / "cookies.txt"))
    process = await asyncio.create_subprocess_exec(
        *command(link, max_bytes, cookies, proxy),
        cwd=directory,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,  # its own process group, so ffmpeg goes down with it
    )
    try:
        _, stderr = await asyncio.wait_for(process.communicate(), TIMEOUT)
    except (TimeoutError, asyncio.CancelledError) as exc:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        await process.wait()
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise FetchError("Download timed out") from None

    info = read_info(directory / "video.info.json")
    output = directory / "video.mp4"
    if info.get("vcodec") == "none":  # the chosen format is sound only
        raise NoVideo(link.url)
    if not output.is_file():
        if expected_size(info) > max_bytes:
            raise TooLarge(link.url)
        error = (stderr or b"").decode(errors="replace").strip().splitlines()
        logger.warning(
            "yt-dlp gave no video for %s: %s", link.url, error[-1][:300] if error else process.returncode
        )
        raise FetchError(link.url)
    if output.stat().st_size > max_bytes:
        raise TooLarge(link.url)
    width, height, duration = await probe(output)
    return Video(
        output,
        width or as_int(info.get("width")),
        height or as_int(info.get("height")),
        duration or as_int(info.get("duration")),
    )


STREAM = re.compile(r"Stream #.*Video: .*?(\d{2,5})x(\d{2,5})")
DURATION = re.compile(r"Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?)")


async def probe(path: Path) -> tuple[int | None, int | None, int | None]:
    """Width, height and seconds, read from the file itself: Instagram often leaves them out.

    Telegram needs them to show the video in its own shape rather than as a square."""
    process = await asyncio.create_subprocess_exec(
        ffmpeg(),
        "-hide_banner",
        "-i",
        str(path),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await asyncio.wait_for(process.communicate(), 15)
    except TimeoutError:
        process.kill()
        await process.wait()
        return None, None, None
    text = stderr.decode(errors="replace")
    width = height = duration = None
    if match := STREAM.search(text):
        width, height = int(match[1]), int(match[2])
    if match := DURATION.search(text):
        duration = round(int(match[1]) * 3600 + int(match[2]) * 60 + float(match[3])) or None
    return width, height, duration


BROWSER = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/18.0 Safari/605.1.15"
)
POST_IN_PAGE = re.compile(r"https://www\.instagram\.com/(?:reels?|p|tv)/[A-Za-z0-9_-]+/")


async def resolve(link: Link, proxy: str | None = None) -> Link:
    """Follow a share link to the post it stands for. Other links are returned as they are."""
    if not link.share:
        return link
    timeout = aiohttp.ClientTimeout(total=15)
    try:
        async with (
            aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": BROWSER}) as session,
            session.get(link.url, proxy=proxy, max_redirects=5) as response,
        ):
            final = str(response.url)
            page = (await response.content.read(2_000_000)).decode(errors="replace")
    except (aiohttp.ClientError, TimeoutError) as exc:
        raise FetchError(f"Could not open {link.url}: {exc}") from None
    # the redirect usually lands on the post; otherwise the page names it in its canonical link
    for candidate in (final, *POST_IN_PAGE.findall(page)):
        try:
            found = canonical(candidate)
        except Unsupported:
            continue
        if found and not found.share and found.platform == link.platform:
            return found
    raise FetchError(f"{link.url} led to no post")


def read_info(path: Path) -> dict:
    try:
        info = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return info if isinstance(info, dict) else {}


def expected_size(info: dict) -> int:
    formats = info.get("requested_formats") or [info]
    return sum(as_int(f.get("filesize") or f.get("filesize_approx")) or 0 for f in formats)


def as_int(value: object) -> int | None:
    return round(value) if isinstance(value, (int, float)) and value > 0 else None
