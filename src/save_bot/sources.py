"""Which tool reads which link, and what to fall back on when it can't."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from . import fetch, gallery, instagram, threads
from .config import Config
from .links import Link
from .post import Post


async def collect(link: Link, directory: Path, config: Config) -> tuple[Link, fetch.Video | Post]:
    """The post behind a link: one video, or text with photos and videos. Also the link, resolved."""
    try:
        link = await fetch.resolve(link, config.proxy_to(link.platform))
    except fetch.FetchError:
        # Threads now and then turns a server away from a share link; a signed-in visitor gets through
        if link.platform != "threads" or not config.threads_cookies:
            raise
        cookie = await asyncio.to_thread(threads.cookie_header, config.threads_cookies)
        link = await fetch.resolve(link, config.proxy_to(link.platform), cookie)
    limit, cookies, proxy = config.upload_limit, config.cookies, config.proxy_to(link.platform)
    if link.platform == "threads":
        return link, await threads.fetch_post(link, directory, limit, proxy, config.threads_cookies)
    if link.platform == "tiktok" and "/photo/" in link.url:
        return link, await gallery.fetch_gallery(link.url, directory, limit, None, proxy)
    try:
        # yt-dlp gives the best video; a folder of its own keeps its files apart from a fallback's
        work = Path(await asyncio.to_thread(tempfile.mkdtemp, dir=directory))
        # each platform signs in with its own account; TikTok shows everything without one
        signed = {"instagram": cookies, "youtube": config.youtube_cookies}.get(link.platform)
        video = await fetch.fetch_video(link, work, limit, signed, proxy)
    except fetch.NoVideo:
        if link.platform != "tiktok":
            raise
        # a short link that turned out to be a photo post: yt-dlp found only its sound
        return link, await gallery.fetch_gallery(link.url, directory, limit, None, proxy)
    except fetch.TooLarge:
        raise
    except fetch.FetchError:
        if link.platform != "instagram" or "/p/" not in link.url:
            raise
    else:
        if video.items == 1 or link.platform != "instagram" or not cookies:
            return link, video
        # one video of a carousel: yt-dlp leaves out its photos, gallery-dl takes them all
        try:
            return link, await gallery.fetch_gallery(link.url, directory, limit, cookies, proxy)
        except fetch.FetchError:
            return link, video
    # an Instagram post with no video yt-dlp could take: photos, or a carousel
    if cookies:
        try:
            return link, await gallery.fetch_gallery(link.url, directory, limit, cookies, proxy)
        except fetch.FetchError:
            pass
    return link, await instagram.fetch_embed(link, directory, proxy)
