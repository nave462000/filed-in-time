"""Visit a small website politely, and read what a person would see there.

It asks for one thing at a time, at most six pages in all, with a second or more between any two
requests. And it asks for nothing on a host before it knows that host's rules for programs
(robots.txt). Nothing is guessed or decoded: an address the site hides from programs stays hidden.
"""

from __future__ import annotations

import datetime as dt
import itertools
import re
import time
import urllib.parse
from collections.abc import Callable, Iterator
from html.parser import HTMLParser
from typing import NamedTuple

from filed_in_time import messages, pages, robots
from filed_in_time.pages import Download, PageError
from filed_in_time.robots import Rules

MOST_PAGES = 6
"""How many pages we ask a site for: enough for a small group, and no burden for its server."""

PAUSE = 1.0
"""Seconds between two requests to the same site."""

_LONGEST_PAUSE = 10.0
"""A site that asks for longer pauses than this gets one visit, to its home page."""

_LONGEST_VISIT = 300.0
"""Seconds until we leave, whatever is still missing. Most visits take about ten."""

_TIMEOUT = 12
_REFUSED = (401, 403)
_BUSY = (429, 503)
_PATIENCE = (10.0, 30.0)
"""Seconds to wait before asking a busy server again, each time."""

Fetch = Callable[[str], Download]
"""Gets one answer from a server, without following it anywhere else."""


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
    is_whole: bool = True
    """Whether the group gave the IRS all of it, and not one page of a school's or town's site."""
    missed: str = ""
    """Why part of it couldn't be read, if that may well work another time."""


class SiteError(Exception):
    """There's nothing to read. The text says why, in a few words."""


NOT_OPEN = "the site doesn't open"
HALF_OPEN = "only part of the site opens"
TOO_BUSY = "the site is too busy"
TURNED_AWAY = "the site turns programs away"


def read_site(website: str, fetch: Fetch | None = None, pause: float = PAUSE) -> Site:
    """The home page, and the few others that are likeliest to say who to write to.

    If the group only has a page on a bigger site, only the pages below that one are read. The
    others would say how to reach the school or town that the site belongs to.
    """
    visit = _Visit(fetch or (lambda url: pages.open_once(url, _TIMEOUT)), pause)
    home = _open_home(website, visit)
    found = [parse(home)]
    is_whole = _is_whole(website, home.url)
    visit.pause = max(pause, visit.rules(home.url).delay)
    if visit.pause > _LONGEST_PAUSE:
        return Site(tuple(found), is_whole=is_whole)

    def stay(url: str) -> None:
        if not _is_theirs(url, home.url, is_whole):
            raise PageError("leads away from the group's site")

    missed = ""
    for url in itertools.islice(_likely_pages(found[0], is_whole), _MOST_LINKS):
        if visit.pages == MOST_PAGES or missed == TOO_BUSY:
            break
        try:
            found.append(parse(visit.open(url, stay)))
        except PageError as error:
            missed = _missed(error) or missed
    listed_at = ""
    edits: tuple[dt.date, ...] = ()
    if missed != TOO_BUSY:
        try:
            listed_at, edits = _edits(home.url, visit, stay)
        except PageError as error:
            missed = _missed(error) or missed
    return Site(tuple(found), listed_at, edits, is_whole, missed)


def _missed(error: PageError) -> str:
    """What a page that failed says about its site, if anything. A missing page is just missing."""
    return TOO_BUSY if error.status in _BUSY else HALF_OPEN if error.may_pass else ""


class _ClosedError(PageError):
    """The rules of the host don't let programs open this page."""


class _Visit:
    """Asks a website for one thing at a time, under the rules of every host it's sent on to."""

    def __init__(self, fetch: Fetch, pause: float) -> None:
        self.pause = pause
        self.pages = 0
        """How many pages it has asked for."""
        self._fetch = fetch
        self._rules: dict[str, Rules | PageError] = {}
        """What was at each address of a robots.txt, or why nobody can say."""
        self._has_asked = False
        self._ends = time.monotonic() + _LONGEST_VISIT

    def open(self, url: str, check: Callable[[str], None]) -> Download:
        """Open a page, wherever it's sent on to. `check` can object to each address on the way."""
        for step in range(pages.MOST_REDIRECTS + 1):
            check(url)
            if not self.rules(url).allow(url):
                raise _ClosedError("closed to programs")
            self.pages += step == 0
            answer = self._ask(url)
            if not answer.leads_to:
                return answer
            url = answer.leads_to
        raise PageError("sent from one address to the next without end")

    def rules(self, url: str) -> Rules:
        """What a host's robots.txt lets programs open. Without that file, it's everything."""
        parts = urllib.parse.urlsplit(url)
        where = f"{parts.scheme}://{parts.netloc.lower()}/robots.txt"
        found: Rules | PageError = Rules()
        asked: list[str] = []
        while where not in self._rules and len(asked) <= pages.MOST_REDIRECTS:
            asked.append(where)
            try:
                answer = self._ask(where)
            except PageError as error:
                if error.status in _BUSY or not 400 <= (error.status or 0) < 500:
                    found = error  # There may be rules, but nobody can say what they are.
                break
            if not answer.leads_to:
                self._rules[where] = robots.parse(answer.html)
            elif "/robots.txt" in urllib.parse.urlsplit(answer.leads_to).path:
                where = answer.leads_to
            else:
                break  # Some sites send every visitor to one page. That isn't a list of rules.
        found = self._rules.get(where, found)
        self._rules |= dict.fromkeys(asked, found)
        if isinstance(found, PageError):
            raise found
        return found

    def _ask(self, url: str) -> Download:
        """Send one request. A server that says it's busy gets some time before we ask again.

        That's often the company that hosts the site, when we read several of its sites at once.
        """
        waits = list(_PATIENCE)
        while True:
            if time.monotonic() > self._ends:
                raise PageError("the visit takes too long", may_pass=True)
            if self._has_asked:
                time.sleep(self.pause)
            self._has_asked = True
            try:
                return self._fetch(url)
            except PageError as error:
                if error.status not in _BUSY or not waits or error.retry_after > max(waits):
                    raise
                time.sleep(max(waits.pop(0), error.retry_after))


# Opening it

_WALLED = ("facebook.com", "instagram.com", "linkedin.com", "twitter.com", "x.com", "youtube.com")
_WALLED_OFF = "only a page on a social network"


def is_walled(url: str) -> bool:
    """Whether it's on a network that shows its pages only to people who sign in."""
    host = host_of(url)
    return any(host == network or host.endswith(f".{network}") for network in _WALLED)


def host_of(url: str) -> str:
    """The name of the computer in an address, without "www.". Blank if it makes no sense."""
    try:
        return (urllib.parse.urlsplit(url).hostname or "").removeprefix("www.")
    except ValueError:
        return ""


def _open_home(website: str, visit: _Visit) -> Download:
    """Small sites are often set up for only one way of writing their address, so try them all.

    But one that turns us away has answered, and one that's busy has enough to do.
    """

    def check(url: str) -> None:
        if is_walled(url):
            raise SiteError(_WALLED_OFF)

    parts = urllib.parse.urlsplit(website)
    rest = parts.path + (f"?{parts.query}" if parts.query else "")
    given = f"{parts.scheme}://{parts.hostname}{rest}"
    names = (host_of(website), f"www.{host_of(website)}")
    ways = (f"{scheme}://{name}{rest}" for scheme in ("https", "http") for name in names)
    for url in dict.fromkeys((given, *ways)):
        try:
            return visit.open(url, check)
        except _ClosedError as error:
            raise SiteError("the site asks programs to stay away") from error
        except PageError as error:
            if error.status in _BUSY:
                raise SiteError(TOO_BUSY) from error
            if error.status in _REFUSED:
                raise SiteError(TURNED_AWAY) from error
    raise SiteError(NOT_OPEN)


_HOME = re.compile(
    r"/(home|index|default|main|welcome|en|(about|contact)([_-]?us)?)(\.\w+)?/?$", re.IGNORECASE
)


def _is_front_door(url: str) -> bool:
    """Whether an address stands for a whole site, such as "club.example/index.html"."""
    parts = urllib.parse.urlsplit(url)
    return not parts.query and _HOME.sub("/", parts.path).strip("/") == ""


def _is_whole(website: str, home: str) -> bool:
    """Whether a whole site is the group's, and not just one page of a school's or town's.

    A group's own address can lead to such a page, too.
    """
    return _is_front_door(website) and (host_of(home) == host_of(website) or _is_front_door(home))


def same_site(website: str) -> str:
    """The same for every way of writing the address of one site, or of one page on a bigger one."""
    return host_of(website) if _is_front_door(website) else messages.same_address(website)


def _folder(url: str) -> str:
    """Where the pages below another are: "/library/" for "/library" or "/library/index.html"."""
    path = _HOME.sub("/", urllib.parse.urlsplit(url).path)
    folder, _, last = path.rpartition("/")
    return f"{folder}/" if "." in last or not last else f"{path}/"


def _is_theirs(url: str, home: str, is_whole: bool) -> bool:
    """Whether a page belongs to the group: to its site, or below its page on a bigger one."""
    if is_whole or host_of(url) != host_of(home):
        return host_of(url) == host_of(home)
    folder = _folder(home)  # If that's "/", every page would be below it.
    return folder != "/" and urllib.parse.urlsplit(url).path.startswith(folder)


_MOST_LINKS = 100
"""How many likely links are looked at, however many a page may have."""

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


def _likely_pages(home: Page, is_whole: bool) -> Iterator[str]:
    """Links worth following on the group's site: first contacts, then people, then dates."""
    seen = {messages.same_address(home.url)}
    links = [link for link in home.links if _is_theirs(link[0], home.url, is_whole)]
    for pattern in _LIKELY:
        for url, words in links:
            path = urllib.parse.urlsplit(url).path
            if (
                not _NOT_A_PAGE.search(path)
                and messages.same_address(url) not in seen
                and (pattern.search(words) or pattern.search(path))
            ):
                seen.add(messages.same_address(url))
                yield url


_LAST_CHANGED = re.compile(r"<lastmod>\s*(?:<!\[CDATA\[\s*)?(\d{4}-\d\d-\d\d)", re.IGNORECASE)


def _edits(
    home: str, visit: _Visit, stay: Callable[[str], None]
) -> tuple[str, tuple[dt.date, ...]]:
    """The site's list of its own pages, made for search engines, says when each one changed.

    `stay` turns down the list of a bigger site. It says nothing about the group's page.
    """
    named = [url for url in visit.rules(home).lists if host_of(url) == host_of(home)]
    listed = visit.open(named[0] if named else urllib.parse.urljoin(home, "/sitemap.xml"), stay)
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
    lines = (" ".join(raw.split())[:_LONGEST_LINE] for raw in "".join(parser.parts).splitlines())
    # Each bit of text by itself. Joined up, a word next to an address would become part of it.
    shown = (match.group() for part in parser.parts for match in _EMAIL.finditer(part))
    # One that's only there in some code was hidden from programs, and stays hidden.
    source = urllib.parse.unquote(download.html).lower()
    addresses = (address.strip(".").lower() for address in (*parser.mailto, *shown))
    distinct = itertools.islice(dict.fromkeys(addresses), _MOST_ADDRESSES)
    return Page(
        url=download.url,
        title=" ".join(parser.title.split()),
        lines=tuple(itertools.islice(filter(None, lines), _MOST_LINES)),
        links=tuple(parser.links),
        addresses=tuple(
            address
            for address in distinct
            if address in source and messages.is_email_address(address)
        ),
        takes_messages=parser.takes_messages,
    )


# Starting only where a word does keeps a page that's one endless word from taking hours.
_EMAIL = re.compile(r"(?<![A-Za-z0-9._%+'-])[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
# No honest page needs more than this, and a hostile one could keep us busy for hours.
_LONGEST_LINE = 5_000
_MOST_LINES = 10_000
_MOST_ADDRESSES = 500
_LONGEST_LINK = 2_000
_MOST_LINKS_KEPT = 5_000


class _Visitor(HTMLParser):
    """Collects what a person would see, line by line.

    Text that's hidden doesn't count. Some is there to trap programs, or was put there by whoever
    broke into the site. Menus and forms do, because many wait for a script or a click to show them.
    """

    _UNSEEN = ("script", "style", "noscript", "template", "svg", "select", "datalist", "textarea")
    _WITHOUT_END = (
        "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source",
        "track", "wbr",
    )  # fmt: skip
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
        self._unseen = ""
        """The element we're in that nobody sees, if we're in one."""
        self._depth = 0
        self._in_title = False
        self._link = ""
        self._words: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if self._unseen:
            self._depth += tag == self._unseen
        elif tag not in self._WITHOUT_END and (tag in self._UNSEEN or _is_hidden(values)):
            self._unseen, self._depth = tag, 1
        self._in_title = tag == "title" and not self._unseen
        if tag == "textarea":
            # Not the box under a blog post, or the ones that are there to catch robots.
            name = f"{values.get('name')} {values.get('id')}".lower()
            self.takes_messages |= not re.search(r"comment|captcha|ak_hp", name)
        self._gap(tag)
        if tag == "a":
            self._end_link()
            self._start_link((values.get("href") or "").strip())

    def handle_endtag(self, tag: str) -> None:
        if self._unseen and tag == self._unseen:
            self._depth -= 1
            self._unseen = self._unseen if self._depth else ""
        self._in_title &= tag != "title"
        self._gap(tag)
        if tag == "a":
            self._end_link()

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data[: _LONGEST_LINE - len(self.title)]
            return
        self._words.append(data)
        if not self._unseen:
            self.parts.append(data)

    def close(self) -> None:
        super().close()
        self._end_link()

    def _gap(self, tag: str) -> None:
        if tag not in self._INLINE:
            self.parts.append(" " if tag == "a" else "\n")

    def _start_link(self, href: str) -> None:
        if href.lower().startswith("mailto:"):
            if not self._unseen:
                self.mailto.append(urllib.parse.unquote(href[7:].partition("?")[0]).strip())
        elif href and len(href) <= _LONGEST_LINK and len(self.links) < _MOST_LINKS_KEPT:
            try:
                url = urllib.parse.urldefrag(urllib.parse.urljoin(self._url, href)).url
                self._link = url if urllib.parse.urlsplit(url).hostname else ""
            except ValueError:
                self._link = ""

    def _end_link(self) -> None:
        if self._link.startswith(("http://", "https://")):
            self.links.append((self._link, " ".join("".join(self._words).split())))
        self._link, self._words = "", []


def _is_hidden(attributes: dict[str, str | None]) -> bool:
    """Whether an element says that it isn't shown. Traps for programs often do."""
    style = "".join((attributes.get("style") or "").lower().split())
    return "hidden" in attributes or "display:none" in style
