"""Which tool reads which link, and what to fall back on when it can't."""

from __future__ import annotations

import asyncio
import logging
import tempfile
from pathlib import Path

from . import fetch, gallery, instagram, threads
from .config import Config
from .links import Link, Unsupported, find_link, unwrap
from .post import Media, Post

logger = logging.getLogger(__name__)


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
        post = await threads.fetch_post(link, directory, limit, proxy, config.threads_cookies)
        if post.attached and not post.media:
            post.media = await attached_media(post.attached, directory, config)
            if not post.media:
                # an article, a video elsewhere, or a reel that didn't come: the link itself, to open
                post.text = "\n\n".join(part for part in (post.text, unwrap(post.attached)) if part)
        return link, post
    if link.platform == "tiktok" and "/photo/" in link.url:
        return link, await gallery.fetch_gallery(link.url, directory, limit, None, proxy)
    try:
        # yt-dlp gives the best video; a folder of its own keeps its files apart from a fallback's
        work = Path(await asyncio.to_thread(tempfile.mkdtemp, dir=directory))
        # TikTok shows everything without an account
        signed = cookies if link.platform == "instagram" else None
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


async def attached_media(url: str, directory: Path, config: Config) -> list[Media]:
    """The videos and photos behind a reel or a TikTok attached to a Threads post.

    Nothing for other sites, or when they can't be fetched: the post's own text still comes through."""
    try:
        link = find_link(url)
        # a Threads post attached to another could lead on to a third
        if not link or link.platform == "threads":
            return []
        work = Path(await asyncio.to_thread(tempfile.mkdtemp, dir=directory))
        _, found = await collect(link, work, config)
    except Unsupported:
        return []
    except fetch.FetchError as exc:
        logger.warning("Nothing to send for the attached %s: %s", link.url, exc)
        return []
    if isinstance(found, Post):
        return found.media
    return [Media("video", link.url, found.path, found.width, found.height, found.duration)]
