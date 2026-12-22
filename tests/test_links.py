"""Which links the bot takes, and what they become."""

from __future__ import annotations

import pytest

from save_bot.links import Link, Unsupported, find_link, find_links

REEL = "https://www.instagram.com/reel/Example123/"
TIKTOK = "https://www.tiktok.com/@nat.k/video/7234567890123456789"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("https://instagram.com/reel/Example123/?igsh=tracking", Link("instagram", REEL)),
        ("https://www.instagram.com/reels/Example123", Link("instagram", REEL)),
        ("https://m.instagram.com/nat/reel/Example123/", Link("instagram", REEL)),
        ("http://www.instagram.com/reel/Example123/", Link("instagram", REEL)),
        (
            "https://www.instagram.com/p/Post_123-x/",
            Link("instagram", "https://www.instagram.com/p/Post_123-x/"),
        ),
        ("https://www.instagram.com/tv/Clip1/", Link("instagram", "https://www.instagram.com/tv/Clip1/")),
        (
            "https://www.instagram.com/share/reel/BAtoken9/?utm_source=ig",
            Link("instagram", "https://www.instagram.com/share/reel/BAtoken9/", share=True),
        ),
        (
            "https://instagram.com/share/BAtoken9",
            Link("instagram", "https://www.instagram.com/share/BAtoken9/", share=True),
        ),
        (TIKTOK + "?is_from_webapp=1&sender_device=pc", Link("tiktok", TIKTOK)),
        (
            "https://m.tiktok.com/v/7234567890123456789.html",
            Link("tiktok", "https://www.tiktok.com/@/video/7234567890123456789"),
        ),
        ("https://vm.tiktok.com/ZMabc123/", Link("tiktok", "https://vm.tiktok.com/ZMabc123/")),
        ("https://vt.tiktok.com/ZSabc123", Link("tiktok", "https://vt.tiktok.com/ZSabc123/")),
        ("https://www.tiktok.com/t/ZTabc123", Link("tiktok", "https://www.tiktok.com/t/ZTabc123/")),
        (
            "https://www.tiktok.com/@nat.k/photo/7234567890123456789?is_from_webapp=1",
            Link("tiktok", "https://www.tiktok.com/@nat.k/photo/7234567890123456789"),
        ),
        # shared from an app, with words around the link and punctuation after it
        (
            "Look at this one https://vm.tiktok.com/ZMabc123/.",
            Link("tiktok", "https://vm.tiktok.com/ZMabc123/"),
        ),
        ("first https://example.com/x then " + REEL, Link("instagram", REEL)),
        (
            "https://www.threads.com/@nat.k/post/DhPost_1?xmt=tracking&slof=1",
            Link("threads", "https://www.threads.com/@nat.k/post/DhPost_1"),
        ),
        (
            "https://threads.net/@nat.k/post/DhPost_1/media",
            Link("threads", "https://www.threads.com/@nat.k/post/DhPost_1"),
        ),
        (
            "🖼 https://www.threads.com/share/QtOken",
            Link("threads", "https://www.threads.com/share/QtOken", share=True),
        ),
        (
            "https://applink.instagram.com/reel/R1/?hl=nb&launch_app_store=true",
            Link("instagram", "https://www.instagram.com/reel/R1/"),
        ),
        ("https://www.threads.net/t/CuOld", Link("threads", "https://www.threads.com/t/CuOld", share=True)),
    ],
)
def test_finds_and_cleans_links(text: str, expected: Link) -> None:
    assert find_link(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "no link here",
        "https://example.com/reel/Example123/",
        "https://tiktok.com.evil.example/@nat/video/1",
        "https://evil.example/?u=https%3A%2F%2Fwww.instagram.com%2Freel%2FX",
        "https://nat@instagram.com.evil.example/reel/Example123/",
        "ftp://www.instagram.com/reel/Example123/",
        "https://instagram.com:8443/reel/Example123/",
        "https://evil.example@instagram.com/reel/Example123/",
    ],
)
def test_ignores_other_sites(text: str) -> None:
    assert find_link(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "https://www.instagram.com/stories/nat/1234/",
        "https://www.instagram.com/nat/",
        "https://applink.instagram.com/nat.k/?hl=nb&launch_app_store=true",
        "https://www.tiktok.com/@nat",
        "https://www.threads.com/@nat.k",
    ],
)
def test_platform_links_it_cannot_save_yet(text: str) -> None:
    with pytest.raises(Unsupported):
        find_link(text)


def test_a_supported_link_wins_over_an_unsupported_one() -> None:
    assert find_link("https://www.instagram.com/stories/nat/1/ and " + REEL) == Link("instagram", REEL)


@pytest.mark.parametrize(
    "text",
    [
        "https://www.google.com/url?sa=t&source=web&url=https://www.tiktok.com/%40nat.k/video/123%3Flang%3Den&ved=x",
        "https://www.google.co.uk/url?q=https://www.tiktok.com/%40nat.k/video/123&sa=U",
        "https://l.instagram.com/?u=https%3A%2F%2Fwww.tiktok.com%2F%40nat.k%2Fvideo%2F123&e=AT0",
    ],
)
def test_links_inside_redirects(text: str) -> None:
    assert find_link(text) == Link("tiktok", "https://www.tiktok.com/@nat.k/video/123")


def test_a_redirect_to_another_site_is_no_link() -> None:
    assert find_link("https://www.google.com/url?url=https://example.com/a") is None


def test_every_link_of_a_message_once_and_in_order() -> None:
    text = f"first {REEL} then https://vm.tiktok.com/ZM1/ and {REEL} again"
    assert find_links(text) == [Link("instagram", REEL), Link("tiktok", "https://vm.tiktok.com/ZM1/")]


def test_links_hidden_behind_words_take_their_place() -> None:
    # Telegram counts places in UTF-16: the emoji before "here" takes two
    text = "🎬 here, and https://vm.tiktok.com/ZM1/"
    assert find_links(text, [(3, REEL), (3, "https://example.com/")]) == [
        Link("instagram", REEL),
        Link("tiktok", "https://vm.tiktok.com/ZM1/"),
    ]


def test_an_unsupported_link_next_to_a_good_one_is_passed_over() -> None:
    assert find_links(f"https://www.instagram.com/nat/ {REEL}") == [Link("instagram", REEL)]
    with pytest.raises(Unsupported):
        find_links("https://www.instagram.com/nat/", [(0, "https://www.instagram.com/stories/nat/1/")])
