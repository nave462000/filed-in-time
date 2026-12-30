"""Visit a small website politely, and read what a person would see there.

It keeps to the site's own rules for programs (robots.txt), opens at most six pages and pauses
between them. Nothing is guessed or decoded: an address the site hides from programs stays hidden.
"""

from __future__ import annotations

import datetime as dt
import itertools
import re
import time
import urllib.parse
import urllib.robotparser
from collections.abc import Callable, Iterator
from html.parser import HTMLParser
from typing import NamedTuple

from filed_in_time import messages, pages
from filed_in_time.pages import Download, PageError

MOST_PAGES = 6
"""How many pages of one site are opened: enough for a small group, and no burden for its server."""

_PAUSE = 1.0
"""Seconds between two pages of the same site."""

_LONGEST_PAUSE = 10.0
"""A site that asks for longer pauses than this gets one visit, to its home page."""

_TIMEOUT = 12
_BUSY = (429, 503)

Fetch = Callable[[str], Download]


class Page(NamedTuple):
    url: str
    title: str
    lines: tuple[str, ...]
    links: tuple[tuple[str, str], ...]
    """The address each link leads to, and its words."""
    addresses: tuple[str, ...]
    """The email addresses it links to or shows, in order."""
    takes_messages: bool
    """Whether it has a form to write a message in."""


class Site(NamedTuple):
    pages: tuple[Page, ...]
    """The ones that were opened, the home page first."""
    list_url: str = ""
    """Where the site keeps its own list of its pages, if it has one."""
    edits: tuple[dt.date, ...] = ()
    """The days that list says something was last changed, the newest first."""


class SiteError(Exception):
    """There's nothing to read. The text says why, in a few words."""


def read_site(website: str, fetch: Fetch | None = None, pause: float = _PAUSE) -> Site:
    """The home page, and the few others that are likeliest to say who to write to."""
    fetch = fetch or (lambda url: pages.download(url, _TIMEOUT))
    home, rules = _open_home(website, fetch, pause)
    if is_walled(home.url):
        raise SiteError(_WALLED_OFF)
    found = [parse(home)]
    pause = max(pause, float(rules.crawl_delay("*") or 0))
    if pause <= _LONGEST_PAUSE:
        for url in _likely_pages(found[0]):
            if len(found) == MOST_PAGES:
                break
            if rules.can_fetch("*", url):
                time.sleep(pause)
                try:
                    opened = fetch(url)
                except PageError:
                    continue
                if _host(opened.url) == _host(home.url):  # It may have been sent on elsewhere.
                    found.append(parse(opened))
    return Site(tuple(found), *_edits(home.url, rules, fetch))


# Opening it

_WALLED = ("facebook.com", "instagram.com", "linkedin.com", "twitter.com", "x.com", "youtube.com")
_WALLED_OFF = "only a page on a social network"


def is_walled(url: str) -> bool:
    """Whether it's on a network that shows its pages only to people who sign in."""
    return site_name(url) in _WALLED


def site_name(url_or_host: str) -> str:
    """The last two parts of a host's name, which is enough to tell one US site from another."""
    host = urllib.parse.urlsplit(url_or_host).hostname if "//" in url_or_host else url_or_host
    return ".".join((host or "").lower().split(".")[-2:])


def _open_home(
    website: str, fetch: Fetch, pause: float
) -> tuple[Download, urllib.robotparser.RobotFileParser]:
    """Small sites are often set up for only one way of writing their address, so try them all."""
    if is_walled(website):
        raise SiteError(_WALLED_OFF)
    parts = urllib.parse.urlsplit(website)
    bare = (parts.hostname or "").removeprefix("www.")
    rest = parts.path + (f"?{parts.query}" if parts.query else "")
    ways = (f"{scheme}://{www}{bare}{rest}" for scheme in ("https", "http") for www in ("", "www."))
    why = "the site doesn't open"
    for url in dict.fromkeys((website, *ways)):
        try:
            rules = _rules(url, fetch, pause)
            home = _patiently(url, fetch, pause) if rules.can_fetch("*", url) else None
            if home and _host(home.url) != _host(url):
                rules = _rules(home.url, fetch, pause)  # It has moved, and has other rules there.
            if home is None or not rules.can_fetch("*", home.url):
                raise SiteError("the site asks programs to stay away")
            return home, rules
        except PageError as error:
            if error.status in (401, 403, *_BUSY):
                why = "the site turns programs away"
    raise SiteError(why)


def _patiently(url: str, fetch: Fetch, pause: float) -> Download:
    """Open a page. If the server says it's busy, give it some time and ask once more."""
    try:
        return fetch(url)
    except PageError as error:
        if error.status not in _BUSY:
            raise
    time.sleep(5 * pause)
    return fetch(url)


def _rules(url: str, fetch: Fetch, pause: float) -> urllib.robotparser.RobotFileParser:
    """What the site's robots.txt lets programs open. Without that file, it's everything."""
    rules = urllib.robotparser.RobotFileParser()
    try:
        text = _patiently(urllib.parse.urljoin(url, "/robots.txt"), fetch, pause).html
    except PageError as error:
        if error.status is None or error.status in _BUSY or error.status >= 500:
            raise  # There may be rules, but nobody can say what they are.
        text = ""
    rules.parse(text.splitlines())
    return rules


_LIKELY = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"contact|reach us|get in touch",
        r"officer|board|leadership|staff|our team|who we are|who-we-are|about",
        r"event|calendar|news|meeting|schedule",
        r"member|join|volunteer",
    )
)
_NOT_A_PAGE = re.compile(r"\.(pdf|docx?|xlsx?|jpe?g|png|gif|webp|ics|zip|mp[34])$", re.IGNORECASE)


def _likely_pages(home: Page) -> Iterator[str]:
    """Links worth following on the same site: first contacts, then people, then dates."""
    seen = {messages.same_address(home.url)}
    here = _host(home.url)
    for pattern in _LIKELY:
        for url, words in home.links:
            path = urllib.parse.urlsplit(url).path
            if (
                _host(url) == here
                and not _NOT_A_PAGE.search(path)
                and messages.same_address(url) not in seen
                and (pattern.search(words) or pattern.search(path))
            ):
                seen.add(messages.same_address(url))
                yield url


def _host(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").removeprefix("www.")


_LAST_CHANGED = re.compile(r"<lastmod>\s*(?:<!\[CDATA\[\s*)?(\d{4}-\d\d-\d\d)", re.IGNORECASE)


def _edits(
    home: str, rules: urllib.robotparser.RobotFileParser, fetch: Fetch
) -> tuple[str, tuple[dt.date, ...]]:
    """The site's list of its own pages, made for search engines, says when each one changed."""
    named = [url for url in rules.site_maps() or [] if _host(url) == _host(home)]
    url = named[0] if named else urllib.parse.urljoin(home, "/sitemap.xml")
    try:
        listed = fetch(url)
    except PageError:
        return "", ()
    days = set()
    for text in _LAST_CHANGED.findall(listed.html):
        try:
            days.add(dt.date.fromisoformat(text))
        except ValueError:
            continue
    return (listed.url, tuple(sorted(days, reverse=True))) if days else ("", ())


# Reading a page


def parse(download: Download) -> Page:
    """Turn a page into lines of text, links and email addresses."""
    parser = _Visitor(download.url)
    parser.feed(download.html)
    parser.close()
    text = "".join(parser.parts)
    lines = (" ".join(raw.split())[:_LONGEST_LINE] for raw in text.splitlines())
    shown = (match.group() for match in _EMAIL.finditer(text))
    addresses = (address.strip(".").lower() for address in (*parser.mailto, *shown))
    return Page(
        url=download.url,
        title=" ".join(parser.title.split()),
        lines=tuple(itertools.islice(filter(None, lines), _MOST_LINES)),
        links=tuple(parser.links),
        addresses=tuple(dict.fromkeys(filter(messages.is_email_address, addresses))),
        takes_messages=parser.takes_messages,
    )


# Starting only where a word does keeps a page that's one endless word from taking hours.
_EMAIL = re.compile(r"(?<![A-Za-z0-9._%+'-])[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_LONGEST_LINE = 5_000
_MOST_LINES = 10_000
"""No honest page needs more, and a hostile one could keep us busy for hours."""


class _Visitor(HTMLParser):
    """Collects what a person would see, line by line."""

    _HIDDEN = ("script", "style", "noscript", "template", "svg")
    _INLINE = (
        "abbr", "b", "bdi", "cite", "code", "em", "font", "i", "img", "label", "mark", "small",
        "span", "strong", "sub", "sup", "time", "u", "wbr",
    )  # fmt: skip

    def __init__(self, url: str) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.title = ""
        self.links: list[tuple[str, str]] = []
        self.mailto: list[str] = []
        self.takes_messages = False
        self._url = url
        self._hidden = 0
        self._in_title = False
        self._link = ""
        self._words: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._hidden += tag in self._HIDDEN
        self._in_title = tag == "title" and not self._hidden
        if tag == "textarea":
            # Not the box under a blog post, or the one that asks if you're a robot.
            name = f"{dict(attrs).get('name')} {dict(attrs).get('id')}".lower()
            self.takes_messages |= "comment" not in name and "captcha" not in name
        self._gap(tag)
        if tag == "a":
            self._end_link()
            self._start_link((dict(attrs).get("href") or "").strip())

    def handle_endtag(self, tag: str) -> None:
        self._hidden = max(0, self._hidden - (tag in self._HIDDEN))
        self._in_title &= tag != "title"
        self._gap(tag)
        if tag == "a":
            self._end_link()

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self._hidden:
            self.parts.append(data)
            self._words.append(data)

    def close(self) -> None:
        super().close()
        self._end_link()

    def _gap(self, tag: str) -> None:
        if tag not in self._INLINE:
            self.parts.append(" " if tag == "a" else "\n")

    def _start_link(self, href: str) -> None:
        if href.lower().startswith("mailto:"):
            self.mailto.append(urllib.parse.unquote(href[7:].partition("?")[0]).strip())
        elif href:
            try:
                url = urllib.parse.urldefrag(urllib.parse.urljoin(self._url, href)).url
                self._link = url if urllib.parse.urlsplit(url).hostname else ""
            except ValueError:
                self._link = ""

    def _end_link(self) -> None:
        if self._link.startswith(("http://", "https://")):
            self.links.append((self._link, " ".join("".join(self._words).split())))
        self._link, self._words = "", []
