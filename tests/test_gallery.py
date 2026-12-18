"""gallery-dl's command line, and reading what it downloaded."""

from __future__ import annotations

import json
from pathlib import Path

from save_bot import gallery, instagram


def test_command_keeps_photos_only_and_passes_cookies_and_proxy() -> None:
    args = gallery.command("https://www.tiktok.com/@nat.k/photo/1", 1000, Path("c.txt"), "socks5h://h:1")
    assert args[-2:] == ["--", "https://www.tiktok.com/@nat.k/photo/1"]
    assert "extractor.tiktok.audio=false" in args
    assert "extractor.instagram.videos=merged" in args
    assert args[args.index("--cookies") + 1] == "c.txt"
    assert args[args.index("--proxy") + 1] == "socks5h://h:1"
    assert args[args.index("--filesize-max") + 1] == "1000"


def test_reads_files_in_order_with_text_and_author(tmp_path: Path) -> None:
    for num, ext in ((2, "mp4"), (1, "jpg"), (3, "png")):
        (tmp_path / f"00{num}.{ext}").write_bytes(b"x")
    meta = {"desc": " Bedrock!  ", "user": "nat.k", "width": 1080, "height": 1920}
    (tmp_path / "001.jpg.json").write_text(json.dumps(meta))
    (tmp_path / "001.mp3").write_bytes(b"sound")  # not a photo or a video: left out
    post = gallery.read_folder(tmp_path)
    assert (post.author, post.text) == ("nat.k", "Bedrock!")
    assert [(m.kind, m.path.name) for m in post.media] == [
        ("photo", "001.jpg"),
        ("video", "002.mp4"),
        ("photo", "003.png"),
    ]
    assert (post.media[0].width, post.media[0].height) == (1080, 1920)


def test_each_photo_keeps_its_own_size(tmp_path: Path) -> None:
    for num, (width, height) in enumerate(((1080, 1920), (1080, 1350)), start=1):
        (tmp_path / f"00{num}.jpg").write_bytes(b"x")
        (tmp_path / f"00{num}.jpg.json").write_text(json.dumps({"width": width, "height": height}))
    post = gallery.read_folder(tmp_path)
    assert [(m.width, m.height) for m in post.media] == [(1080, 1920), (1080, 1350)]


def test_instagram_metadata_names(tmp_path: Path) -> None:
    (tmp_path / "001.jpg").write_bytes(b"x")
    (tmp_path / "001.jpg.json").write_text(json.dumps({"description": "Hello", "username": "nat.k"}))
    post = gallery.read_folder(tmp_path)
    assert (post.author, post.text) == ("nat.k", "Hello")


# the shape of Instagram's embed page, with made-up content
EMBED = """<html><body>
<div class="Header"><img src="https://cdn.example/avatar.jpg"></div>
<div class="EmbeddedMedia"><img class="EmbeddedMediaImage" src="https://cdn.example/small.jpg"
 srcset="https://cdn.example/w320.jpg 320w,https://cdn.example/w584.jpg 584w,
https://cdn.example/w480.jpg 480w"></div>
<div class="Caption"><a class="CaptionUsername"
href="/nat.k/">nat.k</a><br /><br />An egg &amp; a record<br /><a
href="/explore/tags/Egg/">#Egg</a><div class="CaptionComments"><a>View all 3 comments</a></div></div>
<div class="More"><img src="https://cdn.example/other-post.jpg"></div>
</body></html>"""


def test_instagram_embed_gives_the_widest_photo_and_the_caption() -> None:
    post = instagram.parse_embed(EMBED)
    assert post.author == "nat.k"
    assert post.text == "An egg & a record\n#Egg"
    assert [m.url for m in post.media] == ["https://cdn.example/w584.jpg"]
