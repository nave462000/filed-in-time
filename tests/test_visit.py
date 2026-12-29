"""Visit made-up websites. No test here touches the network."""

from __future__ import annotations

import datetime as dt
import itertools
import time

import pytest

from filed_in_time import visit
from filed_in_time.pages import Download, PageError
from filed_in_time.visit import MOST_PAGES, SiteError, parse, read_site


class Web:
    """A made-up web. A number in place of a page is the server's refusal, such as 404.

    "to https://x.example" sends the visitor on.
    """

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
            return Download(url, "", found[3:])
        return Download(url, found)

    def pages_opened(self) -> list[str]:
        aside = ("robots.txt", ".xml")
        return [url.partition("://")[2] for url in self.opened if not url.endswith(aside)]


class Busy(Web):
    """The same, but some pages say they're busy the first few times."""

    def __init__(
        self, pages: dict[str, str | int], busy: dict[str, int], retry_after: float = 0
    ) -> None:
        super().__init__(pages)
        self.busy = busy
        self.retry_after = retry_after

    def __call__(self, url: str) -> Download:
        if self.busy.get(url, 0) > self.opened.count(url):
            self.opened.append(url)
            raise PageError("HTTP 429", 429, self.retry_after)
        return super().__call__(url)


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
    assert pauses == [1] * (len(web.opened) - 1), "one between any two requests"


def test_leaves_out_a_page_that_leads_to_another_site() -> None:
    web = Web(
        {
            "https://garden.example": '<a href="/contact">Contact</a>',
            "https://garden.example/contact": "to https://forms.example/77",
            "https://forms.example/77": "office@forms.example",
        }
    )
    assert len(read_site("https://garden.example", web).pages) == 1
    assert not any("forms.example" in url for url in web.opened), "nobody there was asked"


@pytest.mark.parametrize(("answer", "read"), [("x", MOST_PAGES), (404, 1), (403, 1)])
def test_asks_for_no_more_than_a_few_pages(answer: str | int, read: int) -> None:
    """Those that fail count, too. A 403 is often only for members, so it doesn't end the visit."""
    links = "".join(f'<a href="/news/{n}">News</a>' for n in range(50))
    pages: dict[str, str | int] = {f"https://garden.example/news/{n}": answer for n in range(50)}
    web = Web({"https://garden.example": links} | pages)
    assert len(read_site("https://garden.example", web).pages) == read
    assert len(web.pages_opened()) == MOST_PAGES


def test_a_page_counts_once_however_often_it_is_sent_on() -> None:
    links = "".join(f'<a href="/news/{n}">News</a>' for n in range(50))
    web = Web(
        {
            "https://garden.example": "to https://garden.example/start",
            "https://garden.example/start": "to https://garden.example/en/home",
            "https://garden.example/en/home": links,
            **{f"https://garden.example/news/{n}": "x" for n in range(50)},
        }
    )
    assert len(read_site("https://garden.example", web).pages) == MOST_PAGES


def test_the_pages_that_fail_at_first_count_too() -> None:
    links = "".join(f'<a href="/news/{n}">News</a>' for n in range(50))
    web = Web({"https://garden.example": 500, "http://garden.example": links})
    read_site("https://garden.example", web)
    assert len(web.pages_opened()) == MOST_PAGES


@pytest.mark.parametrize(
    ("website", "opened", "is_whole"),
    [
        ("https://town.example/library", ["library", "library/contact"], False),
        ("https://town.example/library/", ["library/", "library/contact"], False),
        (
            "https://town.example/library/index.html",
            ["library/index.html", "library/contact"],
            False,
        ),
        # Nobody can say which pages belong to one of these.
        ("https://town.example/library.html", ["library.html"], False),
        ("https://town.example/?page_id=42", ["?page_id=42"], False),
        ("https://town.example/index.php?page=library", ["index.php?page=library"], False),
        ("https://town.example/about-the-library", ["about-the-library"], False),
        ("https://town.example/library/about-us", ["library/about-us", "library/contact"], False),
        ("https://town.example/index.html", ["index.html", "contact", "library/contact"], True),
        ("https://town.example/about-us", ["about-us", "contact", "library/contact"], True),
    ],
)
def test_reads_only_the_groups_own_part_of_a_bigger_site(
    website: str, opened: list[str], is_whole: bool
) -> None:
    """The town's contacts can't help the friends of its library."""
    links = '<a href="/contact">Contact the town</a><a href="/library/contact">Contact us</a>'
    web = Web(
        {
            website: links,
            "https://town.example/contact": "x",
            "https://town.example/library/contact": "x",
            "https://town.example/sitemap.xml": LIST.format("2026-10-02"),
        }
    )
    site = read_site(website, web)
    assert web.pages_opened() == [f"town.example/{path}" for path in opened]
    assert site.is_whole is is_whole
    assert bool(site.edits) is is_whole, "a change to the town's site says nothing about the group"


@pytest.mark.parametrize(
    ("leads_to", "is_whole"),
    [
        ("https://new-library.example/", True),
        ("https://town.example/library", False),
        ("https://town.example/?page_id=42", False),
        ("https://www.library.example/home/welcome-to-us", True),
    ],
)
def test_a_groups_own_address_can_lead_to_a_page_of_a_bigger_site(
    leads_to: str, is_whole: bool
) -> None:
    web = Web({"https://library.example": f"to {leads_to}", leads_to: "x"})
    assert read_site("https://library.example", web).is_whole is is_whole


@pytest.mark.parametrize(
    ("home", "other"),
    [
        ("https://garden.example", "https://club-{}.example/contact"),
        ("https://town.example/library", "https://town.example/clubs/{}/contact"),
    ],
)
def test_links_to_everyone_else_do_not_use_up_its_patience(home: str, other: str) -> None:
    others = "".join(f'<a href="{other.format(n)}">Contact</a>' for n in range(150))
    web = Web({home: f'{others}<a href="{home}/contact">Contact us</a>', f"{home}/contact": "x"})
    assert [page.url for page in read_site(home, web).pages] == [home, f"{home}/contact"]


def test_does_not_follow_a_page_from_the_groups_part_to_the_towns() -> None:
    web = Web(
        {
            "https://town.example/library": '<a href="/library/contact">Contact</a>',
            "https://town.example/library/contact": "to https://town.example/contact",
            "https://town.example/contact": "Town clerk",
        }
    )
    assert len(read_site("https://town.example/library", web).pages) == 1
    assert "https://town.example/contact" not in web.opened


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        ("https://club.example", "http://www.Club.example/index.html", True),
        ("https://club.example/", "https://club.example/home/", True),
        ("https://town.example/library", "http://www.town.example/library/", True),
        ("https://town.example/library", "https://town.example", False),
        ("https://town.example/?page_id=1", "https://town.example/?page_id=2", False),
    ],
)
def test_knows_one_site_by_its_different_addresses(one: str, other: str, same: bool) -> None:
    assert (visit.same_site(one) == visit.same_site(other)) is same


@pytest.mark.parametrize(
    ("robots", "opened"),
    [
        ("User-agent: *\nDisallow: /", []),
        ("User-agent: *\nDisallow: /contact", ["garden.example", "garden.example/about-us"]),
        ("User-agent: *\nCrawl-delay: 60", ["garden.example"]),
        (
            "User-agent: *\nSitemap: https://[domain]/m",
            ["garden.example", "garden.example/contact", "garden.example/about-us"],
        ),
        (500, []),
        (403, ["garden.example", "garden.example/contact", "garden.example/about-us"]),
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


@pytest.mark.parametrize("new", ["new-garden.example", "www.garden.example"])
@pytest.mark.parametrize(
    ("rules", "read"), [("", 2), ("Disallow: /contact", 1), ("Disallow: /", 0)]
)
def test_asks_for_the_rules_of_every_host_before_anything_else(
    new: str, rules: str, read: int
) -> None:
    """A site that has moved can have other rules in the new place, even if that's only "www."."""
    web = Web(
        {
            "https://garden.example": f"to https://{new}/",
            f"https://{new}/": '<a href="/contact">Contact</a>',
            f"https://{new}/contact": "x",
            f"https://{new}/robots.txt": f"User-agent: *\n{rules}",
        }
    )
    if read:
        assert len(read_site("https://garden.example", web).pages) == read
    else:
        with pytest.raises(SiteError, match="asks programs to stay away"):
            read_site("https://garden.example", web)
    there = [url for url in web.opened if new in url]
    assert there[0] == f"https://{new}/robots.txt"
    assert len([url for url in there if not url.endswith(".xml")]) == 1 + read


def test_rules_can_be_kept_somewhere_else_too() -> None:
    web = Web(
        {
            "https://garden.example/robots.txt": "to https://www.garden.example/robots.txt",
            "https://garden.example": "to https://www.garden.example/",
            "https://www.garden.example/robots.txt": "User-agent: *\nDisallow: /contact",
            "https://www.garden.example/": '<a href="/contact">Contact</a>',
        }
    )
    assert len(read_site("https://garden.example", web).pages) == 1
    assert web.opened.count("https://www.garden.example/robots.txt") == 1, "once is enough"


@pytest.mark.parametrize(
    "page",
    [
        "https://www.facebook.com/garden",
        "https://town.example/club",
        "https://hosts.example/login?next=/robots.txt",
    ],
)
def test_a_page_is_no_list_of_rules(page: str) -> None:
    """Many small sites send every visitor to one page somewhere else, whatever they ask for."""
    web = Web({"https://garden.example/robots.txt": f"to {page}", "https://garden.example": "x"})
    assert read_site("https://garden.example", web).pages
    assert page not in web.opened, "nobody there was asked"


@pytest.mark.parametrize(
    "robots", ["to https://garden.example/robots.txt", "to https://nowhere.example/robots.txt"]
)
def test_rules_that_cannot_be_reached_are_no_permission(robots: str) -> None:
    """A loop is like having none, the standard says. A host that doesn't answer isn't."""
    web = Web({"https://garden.example": "x", "https://garden.example/robots.txt": robots})
    if "nowhere" not in robots:
        assert read_site("https://garden.example", web).pages
        return
    with pytest.raises(SiteError, match="doesn't open"):
        read_site("https://garden.example", web)
    assert "https://garden.example" not in web.opened


def test_one_host_is_one_host_however_it_is_written() -> None:
    web = Web(
        {
            "https://garden.example": '<a href="https://GARDEN.example/contact">Contact</a>',
            "https://GARDEN.example/contact": "x",
        }
    )
    assert len(read_site("https://Garden.EXAMPLE", web).pages) == 2
    assert [url for url in web.opened if url.endswith("robots.txt")] == [
        "https://garden.example/robots.txt"
    ]
    broken = Web({"https://garden.example": 500})
    with pytest.raises(SiteError):
        read_site("https://Garden.EXAMPLE", broken)
    asked = [url.lower() for url in broken.opened]
    assert len(asked) == len(set(asked))


def test_a_host_that_does_not_answer_is_asked_once(pauses: list[float]) -> None:
    """Several ways of writing an address can lead to the same dead one."""
    there = "to https://nowhere.example/"
    ways = [
        f"{scheme}://{www}garden.example" for scheme in ("https", "http") for www in ("", "www.")
    ]
    web = Web(dict.fromkeys(ways, there))
    with pytest.raises(SiteError, match="doesn't open"):
        read_site("https://garden.example", web)
    assert web.opened.count("https://nowhere.example/robots.txt") == 1
    assert pauses == [1] * (len(web.opened) - 1), "it may have heard us, so it gets a break too"
    assert len(web.pages_opened()) == 4


def test_never_opens_a_page_that_a_link_only_leads_to_if_it_is_closed() -> None:
    web = Web(
        {
            "https://garden.example": '<a href="/contact">Contact</a>',
            "https://garden.example/contact": "to https://garden.example/members",
            "https://garden.example/members": "x",
            "https://garden.example/robots.txt": "User-agent: *\nDisallow: /members",
        }
    )
    assert len(read_site("https://garden.example", web).pages) == 1
    assert "https://garden.example/members" not in web.opened


@pytest.mark.parametrize(
    ("delay", "taken"), [("0.5", [1, 1, 1]), ("2.5", [1, 2.5, 2.5]), ("60", [1])]
)
def test_waits_as_long_as_a_site_asks(delay: str, taken: list[float], pauses: list[float]) -> None:
    """If that's very long, it looks at the first page only."""
    web = Web(
        {
            "https://garden.example": '<a href="/contact">Contact</a>',
            "https://garden.example/contact": "x",
            "https://garden.example/robots.txt": f"User-agent: *\nCrawl-delay: {delay}",
        }
    )
    read_site("https://garden.example", web)
    assert pauses == taken
    assert ("https://garden.example/sitemap.xml" in web.opened) is (len(taken) > 1)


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


BUSY_CLUB: dict[str, str | int] = {
    "https://garden.example": '<a href="/contact">Contact</a><a href="/about-us">About us</a>',
    "https://garden.example/contact": "x",
    "https://garden.example/about-us": "x",
    "https://www.garden.example": "x",
}


@pytest.mark.parametrize(
    ("busy", "read", "waits"),
    [
        ({"https://garden.example/robots.txt": 1}, 3, [10]),
        ({"https://garden.example": 2}, 3, [10, 30]),
        ({"https://garden.example/contact": 1}, 3, [10]),
        ({"https://garden.example/contact": 9}, 1, [10, 30]),
        ({"https://garden.example/sitemap.xml": 2}, 3, [10, 30]),
    ],
)
def test_a_busy_server_gets_some_time(
    busy: dict[str, int], read: int, waits: list[float], pauses: list[float]
) -> None:
    web = Busy(BUSY_CLUB, busy)
    assert len(read_site("https://garden.example", web).pages) == read
    assert [pause for pause in pauses if pause > 1] == waits


def test_a_server_that_stays_busy_is_left_alone() -> None:
    """Nobody tries another way in, though "www." would work."""
    web = Busy(BUSY_CLUB, {"https://garden.example": 9})
    with pytest.raises(SiteError, match="the site is too busy"):
        read_site("https://garden.example", web)
    home = "https://garden.example"
    assert web.opened == [f"{home}/robots.txt", home, home, home]

    web = Busy(BUSY_CLUB, {f"{home}/robots.txt": 9})
    with pytest.raises(SiteError, match="the site is too busy"):
        read_site("https://garden.example", web)
    assert web.opened == [f"{home}/robots.txt"] * 3


@pytest.mark.parametrize(
    ("retry_after", "waits"), [(5, [10, 30]), (20, [20, 30]), (3600, []), (40, [])]
)
def test_waits_as_long_as_a_busy_server_wants_or_leaves(
    retry_after: float, waits: list[float], pauses: list[float]
) -> None:
    web = Busy(BUSY_CLUB, {"https://garden.example": 9}, retry_after)
    with pytest.raises(SiteError, match="the site is too busy"):
        read_site("https://garden.example", web)
    assert [pause for pause in pauses if pause > 1] == waits


@pytest.mark.parametrize(
    ("answer", "missed"),
    [
        ("x", ""),
        (404, ""),
        (403, ""),
        (500, visit.HALF_OPEN),
        (429, visit.TOO_BUSY),
        ("to https://nowhere.example/", ""),
        ("to https://garden.example/loop", ""),
    ],
)
@pytest.mark.parametrize("path", ["contact", "sitemap.xml"])
def test_says_so_if_part_of_a_site_did_not_open(path: str, answer: str | int, missed: str) -> None:
    """What we're looking for may be there."""
    web = Web(
        {
            "https://garden.example": '<a href="/contact">Contact</a><a href="/about">About</a>',
            "https://garden.example/about": "x",
            "https://garden.example/loop": "to https://garden.example/loop",
            f"https://garden.example/{path}": answer,
        }
    )
    site = read_site("https://garden.example", web)
    assert site.missed == missed
    assert len(site.pages) == 2 + (answer == "x" and path == "contact") - (
        missed == visit.TOO_BUSY and path == "contact"
    ), "a busy server isn't asked for the rest"


def test_a_missing_page_does_not_make_up_for_one_that_failed() -> None:
    web = Web(
        {
            "https://garden.example": '<a href="/contact">Contact</a><a href="/about">About</a>',
            "https://garden.example/contact": 500,
        }
    )
    assert read_site("https://garden.example", web).missed == visit.HALF_OPEN
    assert "https://garden.example/about" in web.opened


def test_a_visit_that_takes_too_long_has_missed_something(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = itertools.count(0, 90)
    monkeypatch.setattr(time, "monotonic", lambda: next(clock))
    assert read_site("https://garden.example", Web(BUSY_CLUB)).missed == visit.HALF_OPEN


def test_a_no_is_a_no() -> None:
    """It could try "www." or "http://", but that's hardly ever another server."""
    web = Web({"https://garden.example": 403, "https://www.garden.example": "x"})
    with pytest.raises(SiteError, match="turns programs away"):
        read_site("https://garden.example", web)
    assert web.opened == ["https://garden.example/robots.txt", "https://garden.example"]


def test_leaves_after_a_few_minutes_whatever_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = itertools.count(0, 90)
    monkeypatch.setattr(time, "monotonic", lambda: next(clock))
    web = Web(BUSY_CLUB)
    assert len(read_site("https://garden.example", web).pages) == 2
    assert web.opened[-1] == "https://garden.example/contact"


def test_leaves_when_a_server_gets_busy() -> None:
    web = Busy(BUSY_CLUB, {"https://garden.example/contact": 9})
    read_site("https://garden.example", web)
    assert web.opened[-3:] == ["https://garden.example/contact"] * 3, "and nothing after that"


@pytest.mark.parametrize(
    ("web", "why"),
    [
        ({}, "the site doesn't open"),
        ({"https://garden.example": 404}, "the site doesn't open"),
        ({"https://garden.example": 403}, "the site turns programs away"),
        ({"https://garden.example": 503}, "the site is too busy"),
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
    made_up = Web(web)
    with pytest.raises(SiteError) as error:
        read_site("https://garden.example", made_up)
    assert str(error.value) == why
    assert not any("facebook" in url for url in made_up.opened)


@pytest.mark.parametrize("url", ["https://www.facebook.com/garden", "https://m.Facebook.com/a"])
def test_never_opens_a_social_network(url: str) -> None:
    web = Web({url: "x"})
    with pytest.raises(SiteError, match="social network"):
        read_site(url, web)
    assert not web.opened
    assert not visit.is_walled("https://notfacebook.com")


LIST = """<?xml version="1.0"?><urlset><url><loc>https://garden.example/</loc><lastmod>{}</lastmod>
</url><url><lastmod><![CDATA[2025-03-09T10:00:00+00:00]]></lastmod></url></urlset>"""


@pytest.mark.parametrize(
    "where", ["https://garden.example/sitemap.xml", "https://garden.example/m"]
)
def test_the_sites_own_list_says_when_it_was_changed(where: str) -> None:
    web = Web(
        {
            "https://garden.example": "x",
            "https://garden.example/robots.txt": f"Sitemap: https://x.example/m\nSitemap: {where}",
            where: LIST.format("2026-10-02"),
        }
    )
    site = read_site("https://garden.example", web)
    assert (site.list_url, site.edits) == (where, (dt.date(2026, 10, 2), dt.date(2025, 3, 9)))


@pytest.mark.parametrize(
    "rules", ["Disallow: /sitemap.xml", "Disallow: /*.xml$\nSitemap: https://garden.example/m.xml"]
)
def test_leaves_a_list_alone_that_is_closed(rules: str) -> None:
    web = Web(
        {
            "https://garden.example": "x",
            "https://garden.example/robots.txt": f"User-agent: *\n{rules}",
        }
    )
    assert read_site("https://garden.example", web).edits == ()
    assert not any(url.endswith(".xml") for url in web.opened)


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
    assert page("<svg><title>Icon</title></svg><title>Club</title>").title == "Club"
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


def test_words_next_to_an_address_do_not_become_part_of_it() -> None:
    read = page("<b>President</b><span>robin@garden.example</span><i>Oakland</i>")
    assert read.addresses == ("robin@garden.example",)
    assert read.lines == ("Presidentrobin@garden.example" + "Oakland",), "as it's shown"


@pytest.mark.parametrize(
    "hidden",
    [
        '<a href="/cdn-cgi/l/email-protection" data-cfemail="5a35">[email&#160;protected]</a>',
        "robin&#64;garden.example",
        '<a href="&#109;ailto:&#114;obin@garden.example">Write to us</a>',
        "<p hidden>robin@garden.example</p>",
        '<div style="Display: none"><p>x</p><a href="mailto:robin@garden.example">x</a></div>',
        "robin<span>@</span>garden.example",
    ],
)
def test_leaves_an_address_hidden_from_programs_alone(hidden: str) -> None:
    assert page(hidden).addresses == ()


@pytest.mark.parametrize("address", ["robin@garden.example", "robin%40garden.example"])
def test_an_address_in_a_link_may_be_written_as_links_are(address: str) -> None:
    assert page(f'<a href="mailto:{address}">x</a>').addresses == ("robin@garden.example",)


def test_what_nobody_sees_is_no_evidence() -> None:
    """The second is how a hacked site advertises a casino."""
    read = page(
        "<select><option>Oregon<option>Ohio</select><textarea>May 2, 2026</textarea>"
        "<div style='display:none'><div>Win in 2026"
        "</div>Play</div><p>We meet<img hidden> on Tuesday</p><template>x</template>"
    )
    assert read.lines == ("We meet on Tuesday",)


def test_menus_and_forms_may_wait_for_a_click() -> None:
    read = page("<nav hidden><a href='/contact'>Write <b>to us</b></a><textarea></textarea></nav>")
    assert read.links == (("https://garden.example/contact", "Write to us"),)
    assert read.takes_messages


@pytest.mark.parametrize(
    ("html", "takes_messages"),
    [
        ('<form><textarea name="message"></textarea></form>', True),
        ('<form style="display:none"><textarea name="message"></textarea></form>', True),
        ('<form><textarea id="comment" name="comment"></textarea></form>', False),
        ('<textarea name="g-recaptcha-response"></textarea>', False),
        ('<textarea name="ak_hp_textarea"></textarea>', False),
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


def test_a_page_full_of_links_and_addresses_is_no_trouble() -> None:
    """Compared one by one with a big page, each address would take a moment."""
    started = time.perf_counter()
    addresses = page(" ".join(f"a{n}@x.example" for n in range(150_000))).addresses
    links = page("".join(f"<a href='{'b' * (n % 9)}'>" for n in range(200_000))).links
    assert time.perf_counter() - started < 10
    assert len(addresses) == visit._MOST_ADDRESSES
    assert len(links) == visit._MOST_LINKS_KEPT
    assert page(f"<a href='/{'c' * 3_000}'>x</a>").links == ()
    assert len(page(f"<title>{'very long ' * 100_000}").title) <= visit._LONGEST_LINE


def test_an_address_that_makes_no_sense_has_no_host() -> None:
    assert visit.host_of("https://[broken") == ""


def test_a_hostile_list_of_pages_is_read_as_fast_as_any() -> None:
    started = time.perf_counter()
    assert not visit._LAST_CHANGED.findall("<lastmod>" + " " * 1_000_000)
    assert time.perf_counter() - started < 5
