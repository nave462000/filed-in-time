"""Visit made-up websites. No test here touches the network."""

from __future__ import annotations

import datetime as dt
import time

import pytest

from filed_in_time import visit
from filed_in_time.pages import Download, PageError
from filed_in_time.visit import MOST_PAGES, SiteError, parse, read_site


class Web:
    """A made-up web. A number in place of a page is the server's refusal, such as 404."""

    def __init__(self, pages: dict[str, str | int]) -> None:
        self.pages = pages
        self.opened: list[str] = []

    def __call__(self, url: str) -> Download:
        self.opened.append(url)
        host = url.split("/")[2]
        if not any(known.split("/")[2] == host for known in self.pages):
            raise PageError("no such host")
        found = self.pages.get(url, 404)
        if isinstance(found, int):
            raise PageError(f"HTTP {found}", found)
        if found.startswith("to "):
            return Download(found[3:], str(self.pages[found[3:]]))
        return Download(url, found)

    def pages_opened(self) -> list[str]:
        aside = ("robots.txt", ".xml")
        return [url.partition("://")[2] for url in self.opened if not url.endswith(aside)]


@pytest.fixture(autouse=True)
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The pauses it takes, without waiting for them."""
    taken: list[float] = []
    monkeypatch.setattr(time, "sleep", taken.append)
    return taken


HOME = """<title>Garden Club</title><a href="/events">Events</a><a href="/about-us">Who we are</a>
<a href="/plants">Plants</a><a href="/contact#form">Write to us</a><a href="/flyer.pdf">Contact</a>
<a href="https://friends.example/contact">Our friends' contact page</a><a href="/">Contact</a>"""


def test_opens_the_home_page_and_the_few_that_say_who_to_write_to(pauses: list[float]) -> None:
    web = Web(
        {
            "https://garden.example": HOME,
            "https://garden.example/contact": "<p>Ask Robin</p>",
            "https://garden.example/about-us": "<p>Since 1990</p>",
            "https://garden.example/events": 500,
        }
    )
    site = read_site("https://garden.example", web)
    assert web.pages_opened() == [
        "garden.example",
        "garden.example/contact",
        "garden.example/about-us",
        "garden.example/events",
    ]
    assert [page.url.rpartition("/")[2] for page in site.pages] == [
        "garden.example",
        "contact",
        "about-us",
    ]
    assert pauses == [1, 1, 1], "one before each page after the first"


def test_leaves_out_a_page_that_leads_to_another_site() -> None:
    web = Web(
        {
            "https://garden.example": '<a href="/contact">Contact</a>',
            "https://garden.example/contact": "to https://forms.example/77",
            "https://forms.example/77": "office@forms.example",
        }
    )
    assert len(read_site("https://garden.example", web).pages) == 1


def test_opens_no_more_than_a_few_pages() -> None:
    links = "".join(f'<a href="/news/{n}">News</a>' for n in range(50))
    pages: dict[str, str | int] = {f"https://garden.example/news/{n}": "x" for n in range(50)}
    web = Web({"https://garden.example": links} | pages)
    assert len(read_site("https://garden.example", web).pages) == MOST_PAGES
    assert len(web.pages_opened()) == MOST_PAGES


@pytest.mark.parametrize(
    ("robots", "opened"),
    [
        ("User-agent: *\nDisallow: /", []),
        ("User-agent: *\nDisallow: /contact", ["garden.example", "garden.example/about-us"]),
        ("User-agent: *\nCrawl-delay: 60", ["garden.example"]),
        (503, []),
    ],
)
def test_keeps_to_the_sites_own_rules(robots: str | int, opened: list[str]) -> None:
    web = Web(
        {
            "https://garden.example": '<a href="/contact">Contact</a><a href="/about-us">About</a>',
            "https://garden.example/contact": "x",
            "https://garden.example/about-us": "x",
            "https://garden.example/robots.txt": robots,
            "http://garden.example/robots.txt": robots,
        }
    )
    try:
        read_site("https://garden.example", web)
    except SiteError:
        assert not opened
    assert web.pages_opened() == opened


def test_reads_the_rules_again_when_a_site_has_moved() -> None:
    web = Web(
        {
            "https://garden.example": "to https://new-garden.example/",
            "https://new-garden.example/": '<a href="/contact">Contact</a>',
            "https://new-garden.example/contact": "x",
            "https://new-garden.example/robots.txt": "User-agent: *\nDisallow: /contact",
        }
    )
    assert len(read_site("https://garden.example", web).pages) == 1


def test_leaves_when_the_new_place_asks_programs_to_stay_away() -> None:
    web = Web(
        {
            "https://garden.example": "to https://new-garden.example/",
            "https://new-garden.example/": "x",
            "https://new-garden.example/robots.txt": "User-agent: *\nDisallow: /",
        }
    )
    with pytest.raises(SiteError, match="asks programs to stay away"):
        read_site("https://garden.example", web)


def test_waits_as_long_as_a_site_asks(pauses: list[float]) -> None:
    web = Web(
        {
            "https://garden.example": '<a href="/contact">Contact</a>',
            "https://garden.example/contact": "x",
            "https://garden.example/robots.txt": "User-agent: *\nCrawl-delay: 5",
        }
    )
    read_site("https://garden.example", web)
    assert pauses == [5]


@pytest.mark.parametrize(
    "works",
    [
        "https://www.garden.example/club",
        "http://garden.example/club",
        "https://garden.example/club",
    ],
)
def test_tries_every_way_a_small_site_may_be_set_up(works: str) -> None:
    site = read_site("https://garden.example/club", Web({works: "<p>Welcome</p>"}))
    assert site.pages[0].url == works


def test_a_busy_server_gets_some_time_and_one_more_try(pauses: list[float]) -> None:
    class Busy(Web):
        def __call__(self, url: str) -> Download:
            if url.endswith(".example") and url not in self.opened:
                self.opened.append(url)
                raise PageError("HTTP 429", 429)
            return super().__call__(url)

    assert read_site("https://garden.example", Busy({"https://garden.example": "<p>Hi</p>"})).pages
    assert pauses == [5]


@pytest.mark.parametrize(
    ("web", "why"),
    [
        ({}, "the site doesn't open"),
        ({"https://garden.example": 404}, "the site doesn't open"),
        ({"https://garden.example": 403}, "the site turns programs away"),
        (
            {"https://garden.example": "x", "https://garden.example/robots.txt": "Disallow: /"},
            "",  # A rule that doesn't say who it's for isn't one.
        ),
        (
            {
                "https://garden.example": "to https://www.facebook.com/login",
                "https://www.facebook.com/login": "Log in",
            },
            "only a page on a social network",
        ),
    ],
)
def test_says_why_there_is_nothing_to_read(web: dict[str, str | int], why: str) -> None:
    if not why:
        assert read_site("https://garden.example", Web(web)).pages
        return
    with pytest.raises(SiteError) as error:
        read_site("https://garden.example", Web(web))
    assert str(error.value) == why


def test_never_opens_a_social_network() -> None:
    web = Web({"https://www.facebook.com/garden": "x"})
    with pytest.raises(SiteError, match="social network"):
        read_site("https://www.facebook.com/garden", web)
    assert not web.opened


LIST = """<?xml version="1.0"?><urlset><url><loc>https://garden.example/</loc><lastmod>{}</lastmod>
</url><url><lastmod><![CDATA[2025-03-09T10:00:00+00:00]]></lastmod></url></urlset>"""


@pytest.mark.parametrize(
    "where", ["https://garden.example/sitemap.xml", "https://garden.example/m"]
)
def test_the_sites_own_list_says_when_it_was_changed(where: str) -> None:
    web = Web(
        {
            "https://garden.example": "x",
            "https://garden.example/robots.txt": f"Sitemap: {where}",
            where: LIST.format("2026-10-02"),
        }
    )
    site = read_site("https://garden.example", web)
    assert (site.list_url, site.edits) == (where, (dt.date(2026, 10, 2), dt.date(2025, 3, 9)))


@pytest.mark.parametrize("listed", ["2026-13-45", "yesterday"])
def test_a_date_that_makes_no_sense_is_left_out(listed: str) -> None:
    web = Web(
        {
            "https://garden.example": "x",
            "https://garden.example/sitemap.xml": LIST.format(listed),
        }
    )
    assert read_site("https://garden.example", web).edits == (dt.date(2025, 3, 9),)


def page(html: str) -> visit.Page:
    return parse(Download("https://garden.example/club/", html))


def test_reads_what_a_visitor_would_see_line_by_line() -> None:
    read = page(
        "<title> Garden\nClub </title><style>p {}</style><script>var x = 'hidden'</script>"
        "<h1>Welcome &amp; hello</h1><p>We meet on <b>Tues</b>day <a href='map'>here</a><br>at noon"
        "<noscript>Turn on scripts</noscript>"
    )
    assert read.title == "Garden Club"
    assert read.lines == ("Welcome & hello", "We meet on Tuesday here", "at noon")
    assert read.links == (("https://garden.example/club/map", "here"),)


def test_finds_the_addresses_it_shows_or_links_to() -> None:
    read = page(
        """<a href="mailto:Robin@Garden.example?subject=Hi">Robin</a> or office@garden.example.
        <a href="mailto:%20treasurer@garden.example">Dues</a> <a href="tel:5105550100">Call</a>
        <a href="http://[broken">x</a> @robin, robin@"""
    )
    assert read.addresses == (
        "robin@garden.example",
        "treasurer@garden.example",
        "office@garden.example",
    )
    assert read.links == ()


def test_leaves_an_address_hidden_from_programs_alone() -> None:
    hidden = '<a href="/cdn-cgi/l/email-protection" data-cfemail="5a35">[email&#160;protected]</a>'
    assert page(hidden).addresses == ()


@pytest.mark.parametrize(
    ("html", "takes_messages"),
    [
        ('<form><textarea name="message"></textarea></form>', True),
        ('<form><textarea id="comment" name="comment"></textarea></form>', False),
        ('<textarea name="g-recaptcha-response"></textarea>', False),
        ('<form><input type="email" name="newsletter"></form>', False),
    ],
)
def test_tells_a_contact_form_from_other_boxes(html: str, takes_messages: bool) -> None:
    assert page(html).takes_messages is takes_messages


@pytest.mark.parametrize("bit", ["a", "a-", "a.", "a@", " ", "x ", "<a ", "&#", "<br>x"])
def test_a_hostile_page_is_read_as_fast_as_any(bit: str) -> None:
    """A pattern that looks back and forth would need hours for some of these."""
    started = time.perf_counter()
    read = page("<p>" + bit * (1_000_000 // len(bit)))
    assert time.perf_counter() - started < 5
    assert len(read.lines) <= visit._MOST_LINES
    assert all(len(line) <= visit._LONGEST_LINE for line in read.lines)


def test_a_hostile_list_of_pages_is_read_as_fast_as_any() -> None:
    started = time.perf_counter()
    assert not visit._LAST_CHANGED.findall("<lastmod>" + " " * 1_000_000)
    assert time.perf_counter() - started < 5
