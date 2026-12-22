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
import tempfile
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
    text: str = ""  # the post's caption
    author: str = ""
    items: int = 1  # more when the video is one of a carousel's


class FetchError(Exception):
    """The link gave no video: private, removed, region-locked, or the platform refused."""


class NoVideo(FetchError):
    """The post exists but has no video, like a TikTok photo post (yt-dlp then gets only its sound)."""


class TooLarge(FetchError):
    """The video is over the upload limit."""

    def __init__(self, url: str, resolution: int | None = None) -> None:
        super().__init__(url)
        self.resolution = resolution  # the smaller side of the video that was too large, if known


SMALLER_TRIES = 3  # lower qualities tried after the best one turns out too large


@cache
def ffmpeg() -> str:
    """ffmpeg merges Instagram's separate video and sound. The system one, or the one bundled in a wheel."""
    if found := shutil.which("ffmpeg"):
        return found
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def command(
    link: Link, max_bytes: int, cookies: Path | None, proxy: str | None, below: int | None = None
) -> list[str]:
    """below: a resolution that was too large. The best quality under it is taken instead."""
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
        "--output",
        "video.%(ext)s",
    ]
    if below:
        # Instagram gives no sizes, so the resolution steps down; where sizes are known, the largest
        # that fits a tenth under the limit wins, the sound coming on top
        args += ["--format-sort", f"res:{below - 1},size:{max_bytes * 9 // 10 // 1024}KiB"]
    if cookies:
        args += ["--cookies", str(cookies)]
    if proxy:
        args += ["--proxy", proxy]
    return [*args, "--", link.url]


async def fetch_video(
    link: Link, directory: Path, max_bytes: int, cookies: Path | None = None, proxy: str | None = None
) -> Video:
    """Download into an empty directory, which the caller removes afterwards.

    Without signing in first: most posts come through that way, and the account behind the cookies is
    used only when the anonymous try fails, so it draws less attention."""
    link = await resolve(link, proxy)

    async def best_that_fits(directory: Path, jar: Path | None) -> tuple[Path, dict]:
        try:
            return await run_ytdlp(link, directory, max_bytes, jar, proxy)
        except TooLarge as exc:
            too_large = exc
        # a long reel in full quality is often over Telegram's limit; a lower one still fits
        for _ in range(SMALLER_TRIES):
            if not too_large.resolution:
                break
            again = Path(await asyncio.to_thread(tempfile.mkdtemp, dir=directory))
            try:
                return await run_ytdlp(link, again, max_bytes, jar, proxy, too_large.resolution)
            except TooLarge as exc:
                # the same resolution again means there is nothing lower
                if exc.resolution and exc.resolution >= too_large.resolution:
                    break
                too_large = exc
        raise too_large

    try:
        output, info = await best_that_fits(directory, None)
    except (NoVideo, TooLarge):
        raise
    except FetchError:
        if not cookies:
            raise
        # a clean folder inside the first, so nothing from the anonymous try gets in the way
        retry = Path(await asyncio.to_thread(tempfile.mkdtemp, dir=directory))
        # yt-dlp writes the cookie jar back; a copy per download keeps parallel downloads apart
        jar = Path(shutil.copy(cookies, retry / "cookies.txt"))
        output, info = await best_that_fits(retry, jar)
    width, height, duration = await probe(output)
    return Video(
        output,
        width or as_int(info.get("width")),
        height or as_int(info.get("height")),
        duration or as_int(info.get("duration")),
        text=caption(info),
        author=username(link.platform, info),
        items=as_int(info.get("n_entries") or info.get("playlist_count")) or 1,
    )


async def run_tool(args: list[str], directory: Path) -> tuple[int | None, bytes]:
    """Run a downloader in its own process group, so a timeout or a cancel takes ffmpeg down with it."""
    process = await asyncio.create_subprocess_exec(
        *args,
        cwd=directory,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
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
    return process.returncode, stderr or b""


async def run_ytdlp(
    link: Link,
    directory: Path,
    max_bytes: int,
    cookies: Path | None,
    proxy: str | None,
    below: int | None = None,
) -> tuple[Path, dict]:
    returncode, stderr = await run_tool(command(link, max_bytes, cookies, proxy, below), directory)

    info = read_info(directory / "video.info.json")
    output = directory / "video.mp4"
    if info.get("vcodec") == "none":  # the chosen format is sound only
        raise NoVideo(link.url)
    resolution = min(as_int(info.get("width")) or 0, as_int(info.get("height")) or 0) or None
    if not output.is_file():
        # yt-dlp skips a file it knows to be too large, and stops one that grows too large on the way,
        # both without an error: Instagram tells no sizes in advance
        if expected_size(info) > max_bytes or (returncode == 0 and info):
            raise TooLarge(link.url, resolution)
        signed_in = " (signed in)" if cookies else ""
        logger.warning("yt-dlp gave no video for %s%s: %s", link.url, signed_in, reason(stderr, returncode))
        raise FetchError(link.url)
    if output.stat().st_size > max_bytes:
        raise TooLarge(link.url, resolution)
    return output, info


def reason(stderr: bytes, returncode: int | None) -> str:
    """The error, after the warnings that often explain it, such as a login wall."""
    lines = (stderr or b"").decode(errors="replace").strip().splitlines()
    told = [line[:300] for line in lines if line.startswith(("WARNING:", "ERROR:"))]
    return " | ".join(told[-4:]) or (lines[-1][:300] if lines else str(returncode))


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


POST_IN_PAGE = re.compile(
    r"https://www\.instagram\.com/(?:reels?|p|tv)/[A-Za-z0-9_-]+/"
    r"|https://www\.threads\.com/@[A-Za-z0-9._]+/post/[A-Za-z0-9_-]+"
)


async def resolve(link: Link, proxy: str | None = None, cookie: str | None = None) -> Link:
    """Follow a share link to the post it stands for. Other links are returned as they are.

    A Cookie header goes to the share link's own site only: aiohttp drops it on a redirect elsewhere."""
    if not link.share:
        return link
    timeout = aiohttp.ClientTimeout(total=15)
    # Instagram and Threads answer a browser with a page built by scripts, and redirect a plain HTTP
    # client straight to the post
    try:
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            # aiohttp speaks only HTTP proxies; with a SOCKS one, Instagram is opened directly
            session.get(
                link.url,
                proxy=http_only(proxy),
                max_redirects=5,
                headers={"Cookie": cookie} if cookie else None,
            ) as response,
        ):
            final = str(response.url)
            page = await read_page(response, 2_000_000)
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
    raise FetchError(f"{link.url} led to no post, but to {final}")


async def read_page(response: aiohttp.ClientResponse, limit: int) -> str:
    """The body as text, up to limit bytes. content.read(n) stops at what has arrived so far."""
    body = bytearray()
    async for chunk in response.content.iter_chunked(1 << 16):
        body += chunk
        if len(body) >= limit:
            break
    return body[:limit].decode(errors="replace")


def http_only(proxy: str | None) -> str | None:
    return proxy if proxy and proxy.lower().startswith(("http://", "https://")) else None


def caption(info: dict) -> str:
    """The post's text. Instagram and TikTok keep it in description: their title is only a stand-in
    like "Video by nat.k"."""
    return str(info.get("description") or "").strip()


def username(platform: str, info: dict) -> str:
    """Instagram keeps the username in channel, TikTok in uploader."""
    key = "channel" if platform == "instagram" else "uploader"
    return str(info.get(key) or "").removeprefix("@")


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
