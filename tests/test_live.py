"""Real links, downloaded for real. Skipped unless LIVE_LINKS names a file of them, one per line:

    video+text https://www.instagram.com/reel/...
    album https://www.threads.com/@.../post/...

The first word is what the link should give: video, photo, album (several items) or text (no media),
with +text when the post has a caption. Lines starting with # are skipped. Run with the bot's own .env,
so cookies and the proxy are the same:

    LIVE_LINKS=live_links.txt uv run pytest tests/test_live.py -v

The file is not in the repository: real posts change and disappear.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from save_bot import fetch, sources
from save_bot.config import load_config
from save_bot.links import find_link


def cases() -> list[tuple[str, str]]:
    path = os.getenv("LIVE_LINKS")
    if not path:
        return []
    lines = Path(path).read_text().splitlines()
    return [tuple(line.split(maxsplit=1)) for line in lines if line.strip() and not line.startswith("#")]


def kind(found: fetch.Video | sources.Post) -> str:
    if isinstance(found, fetch.Video):
        return "video"
    if not found.media:
        return "text"
    return found.media[0].kind if len(found.media) == 1 else "album"


@pytest.mark.skipif(not os.getenv("LIVE_LINKS"), reason="set LIVE_LINKS to a file of real links")
@pytest.mark.parametrize(("expected", "url"), cases() or [("video", "-")])
def test_live(expected: str, url: str, tmp_path: Path) -> None:
    want, _, text = expected.partition("+")
    link = find_link(url)
    assert link, f"not a link the bot takes: {url}"
    _, found = asyncio.run(sources.collect(link, tmp_path, load_config()))
    assert kind(found) == want
    if text:
        assert found.text.strip(), "the caption is missing"
    media = [found.path] if isinstance(found, fetch.Video) else [m.path for m in found.media]
    assert all(path and path.stat().st_size > 0 for path in media)
