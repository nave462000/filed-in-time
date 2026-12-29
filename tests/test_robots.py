"""Read made-up robots.txt files."""

from __future__ import annotations

import time

import pytest

from filed_in_time import robots


def allowed(rules: str, path: str) -> bool:
    return robots.parse(rules).allow(f"https://garden.example{path}")


@pytest.mark.parametrize(
    ("rules", "path", "is_open"),
    [
        ("", "/", True),
        ("User-agent: *\nDisallow: /", "", False),
        ("User-agent: *\nDisallow:", "/", True),
        ("user-agent : *  # everyone\nDISALLOW : /shop # closed", "/shop/1", False),
        ("User-agent: *\nDisallow: /shop", "/about", True),
        ("Disallow: /", "/", True),  # It doesn't say who it's for.
        ("User-agent: SomeBot\nDisallow: /", "/", True),
        # Blank lines mean nothing, and several names share the rules after them.
        ("User-agent: *\n\nDisallow: /", "/", False),
        ("User-agent: *\n\nUser-agent: SomeBot\nDisallow: /", "/", False),
        ("User-agent: SomeBot\nUser-agent: *\nDisallow: /", "/", False),
        ("User-agent: *\nDisallow: /a\nUser-agent: SomeBot\nDisallow: /b", "/b", True),
        ("User-agent: *\nDisallow: /a\nUser-agent: SomeBot\nDisallow: /b", "/a", False),
        ("User-agent: *\nSitemap: https://x.example/s.xml\nDisallow: /a", "/a", False),
        ("User-agent: *\nSitemap: x\nUser-agent: SomeBot\nDisallow: /a", "/a", False),
        # Every group for "*" counts.
        ("User-agent: *\nDisallow: /a\n\nUser-agent: *\nDisallow: /b", "/a", False),
        ("User-agent: *\nDisallow: /a\n\nUser-agent: *\nDisallow: /b", "/b", False),
        # The most specific rule wins, wherever it stands. On a tie, the open one does.
        ("User-agent: *\nDisallow: /shop\nAllow: /shop/open", "/shop/open/1", True),
        ("User-agent: *\nAllow: /\nDisallow: /shop", "/shop", False),
        ("User-agent: *\nDisallow: /shop\nAllow: /shop", "/shop", True),
        # Wildcards.
        ("User-agent: *\nDisallow: /*", "/a", False),
        ("User-agent: *\nDisallow: *", "/a", False),
        ("User-agent: *\nDisallow: /*.pdf$", "/a/b.pdf", False),
        ("User-agent: *\nDisallow: /*.pdf$", "/b.pdf?page=2", True),
        ("User-agent: *\nDisallow: /a$", "/a", False),
        ("User-agent: *\nDisallow: /a$", "/ab", True),
        ("User-agent: *\nDisallow: /*/print", "/a/b/print/1", False),
        ("User-agent: *\nDisallow: /*/print", "/print", True),
        ("User-agent: *\nDisallow: /a*b*c", "/a-b-c", False),
        ("User-agent: *\nDisallow: /a*b*c", "/a-c-b", True),
        ("User-agent: *\nDisallow: /a*a$", "/a", True),
        ("User-agent: *\nDisallow: /*?", "/a?b", False),
        ("User-agent: *\nDisallow: /*?", "/a", True),
        # Two ways of writing one path.
        ("User-agent: *\nDisallow: /our%20team", "/our team", False),
        ("User-agent: *\nDisallow: /über", "/%C3%BCber", False),
    ],
)
def test_keeps_to_the_standard(rules: str, path: str, is_open: bool) -> None:
    assert allowed(rules, path) is is_open


@pytest.mark.parametrize(
    ("lines", "delay"),
    [
        ("Crawl-delay: 5", 5),
        ("Crawl-delay: 2.5", 2.5),
        ("Crawl-delay: 1\nCrawl-delay: 7\nCrawl-delay: 2", 7),
        ("Crawl-delay: soon", 0),
        ("Crawl-delay: -3", 0),
        ("Crawl-delay: nan", 0),
        ("User-agent: SomeBot\nCrawl-delay: 5", 0),
    ],
)
def test_reads_how_long_to_wait(lines: str, delay: float) -> None:
    assert robots.parse(f"User-agent: *\nDisallow: /a\n{lines}").delay == delay


def test_finds_the_sites_lists_of_its_pages() -> None:
    """They're for everyone, whatever stands around them."""
    rules = (
        "Sitemap: https://x.example/1.xml\nUser-agent: SomeBot\nsitemap: https://x.example/2.xml"
    )
    assert robots.parse(rules).lists == ("https://x.example/1.xml", "https://x.example/2.xml")


def test_only_the_start_of_a_giant_file_counts() -> None:
    """The standard asks for at least 500 kibibytes."""
    assert not allowed("User-agent: *\n" + "#" * 511_900 + "\nDisallow: /", "/")
    assert allowed("User-agent: *\n" + "#" * 512_000 + "\nDisallow: /", "/")


@pytest.mark.parametrize("rule", ["Disallow: /" + "*a" * 100, "Disallow: *b" * 40, "*" * 50])
def test_hostile_rules_are_followed_as_fast_as_any(rule: str) -> None:
    started = time.perf_counter()
    rules = robots.parse("User-agent: *\n" + f"{rule}\n" * (1_000_000 // len(rule)))
    for n in range(20):
        rules.allow(f"https://garden.example/{n}{'a' * 1_000_000}")
    assert time.perf_counter() - started < 10
