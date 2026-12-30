"""Open public web pages, and check that a cited one really says what it's cited for.

Plain code, not the model that made the claim. It opens the page and looks for the exact words.
"""

from __future__ import annotations

import codecs
import contextlib
import html
import http.client
import ipaddress
import re
import socket
import ssl
import string
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from email.message import Message
from enum import StrEnum
from functools import cache
from html.parser import HTMLParser
from typing import Any, NamedTuple

_USER_AGENT = "Mozilla/5.0 (compatible; looks for a nonprofit's public contact)"
_MAX_BYTES = 3_000_000
_LONGEST_WAIT = 60
"""Seconds that one page may take altogether."""


class PageCheck(StrEnum):
    FOUND = "found on the page"
    OPENS = "the page opens"
    MISSING = "not found on the page"
    UNREADABLE = "couldn't read the page"


class PageError(Exception):
    """A page couldn't be opened, or isn't text."""

    def __init__(
        self,
        reason: str,
        status: int | None = None,
        retry_after: float = 0,
        may_pass: bool = False,
    ) -> None:
        super().__init__(reason)
        self.status = status
        """What the server answered, such as 404. None if no server did."""
        self.retry_after = retry_after
        """How many seconds a busy server wants to be left alone."""
        self.may_pass = may_pass or status == 429 or (status or 0) >= 500
        """Whether it may well work another time: the server has trouble, or our connection does."""


def check(url: str, wanted: str, fetch: Callable[[str], str] | None = None) -> PageCheck:
    """Look for a quote, email address or phone number on a page."""
    try:
        page = (fetch or read_page)(url)
    except Exception:  # An answer that's paid for mustn't be lost over one odd page.
        return PageCheck.UNREADABLE
    return PageCheck.FOUND if _appears(wanted, page) else PageCheck.MISSING


def _appears(wanted: str, page: str) -> bool:
    if _simplify(wanted) in _simplify(page):
        return True
    digits = re.sub(r"\D", "", wanted)
    is_phone = 10 <= len(digits) <= 11 and len(wanted) <= 20
    return is_phone and digits[-10:] in re.sub(r"\D", "", page)


def _simplify(text: str) -> str:
    """Drop what differs between a page and a faithful copy of it: case, spacing, punctuation."""
    return re.sub(r"[^a-z0-9@]+", "", html.unescape(text).lower())


def read_page(url: str) -> str:
    """A page's text, and after it the addresses its links lead to and its description."""
    parser = _Text()
    parser.feed(download(url).html)
    parser.close()
    return " ".join([*parser.parts, *parser.asides])


class Download(NamedTuple):
    url: str
    html: str
    leads_to: str = ""
    """The address the server sends us on to, if it does. Then there's no page."""


def download(url: str, timeout: float = 20) -> Download:
    """A page as its server sends it, after following any redirects to other public websites."""
    for _ in range(MOST_REDIRECTS + 1):
        answer = open_once(url, timeout)
        if not answer.leads_to:
            return answer
        url = answer.leads_to
    raise PageError("sent from one address to the next without end")


MOST_REDIRECTS = 6


def open_once(url: str, timeout: float = 20) -> Download:
    """One answer from a server: a page, or the address it sends us on to."""
    url = _written_out(url)
    if not is_public(url):
        raise PageError("not a public web address")
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})  # noqa: S310
    status = None
    with _Line() as line:
        try:
            with line.opener.open(request, timeout=timeout) as response:
                status = response.status
                kind = response.headers.get_content_type()
                # Whatever a server calls its robots.txt, it's the site's rules.
                is_text = kind.startswith("text/") or kind.endswith("xml")
                if not is_text and not url.endswith("/robots.txt"):
                    raise PageError(f"{kind} isn't a text page", status)
                raw = response.read(_MAX_BYTES)
                charset = _CHARSET.search(str(response.headers["Content-Type"]))
        except urllib.error.HTTPError as error:
            error.close()
            if error.code in _REDIRECTS and (to := error.headers.get("Location")):
                return Download(url, "", _sent_on(url, to))
            raise PageError(str(error), error.code, _retry_after(error.headers)) from error
        except http.client.InvalidURL as error:
            raise PageError(str(error)) from error
        except (OSError, http.client.HTTPException, ValueError) as error:
            reason = _TOO_SLOW if line.is_cut else str(error)
            raise PageError(reason, status, may_pass=True) from error
        if line.is_cut:
            raise PageError(_TOO_SLOW, status, may_pass=True)
    return Download(url, _decoded(raw, charset[1].lower() if charset else "utf-8"))


_TOO_SLOW = "the page takes too long to arrive"
_REDIRECTS = (301, 302, 303, 307, 308)


def _sent_on(url: str, to: str) -> str:
    """The full address that a redirect leads to. Servers don't always write it properly."""
    try:
        return urllib.parse.urljoin(url, to.encode("latin-1", "replace").decode("utf-8", "replace"))
    except ValueError as error:
        raise PageError("sent on to an address that makes no sense") from error


def _retry_after(headers: Message) -> float:
    """What a server says about when to come back. It can also give a date, but few do."""
    wait = headers.get("Retry-After", "").strip()
    return float(wait) if re.fullmatch(r"\d{1,9}", wait) else 0


def _written_out(url: str) -> str:
    """An address as a server wants it: accents and spaces as codes, and no mark for a place."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return ""
    path, query = (urllib.parse.quote(part, safe=string.punctuation) for part in parts[2:4])
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, ""))


# Python's own way to read this from a header would decode part of it with any encoding it names.
_CHARSET = re.compile(r"""charset\s*=\s*["']?([\w.:-]+)""", re.IGNORECASE)
# The encodings that browsers know. Python has more, and some of those take it hours to read.
_WEB_ENCODING = re.compile(
    r"utf-?8|(us-)?ascii|iso-?8859-\d\d?|latin-?1|(windows-|cp)125\d|koi8-[ru]|macintosh"
    r"|gb2312|gbk|gb18030|big5|euc-(jp|kr)|shift[_-]jis|iso-2022-jp|utf-16(le|be)?"
)


def _decoded(raw: bytes, charset: str) -> str:
    if raw.startswith(codecs.BOM_UTF8):
        charset = "utf-8-sig"  # A mark at the start of a file says more than its server does.
    elif not _WEB_ENCODING.fullmatch(charset):
        charset = "utf-8"
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:  # The pattern fits a few that nobody has, such as "iso-8859-12".
        return raw.decode("utf-8", errors="replace")


class _Line:
    """The connection for one page. It leads only to the internet, and lasts a minute at most.

    A timeout alone wouldn't do. It starts over with every byte, so a server that sends one now and
    then could hold us up for days.
    """

    def __init__(self) -> None:
        self.is_cut = False
        self.opener = urllib.request.OpenerDirector()
        # Not the part that follows redirects. It would first read all of the page that sends us on.
        for part in (
            urllib.request.ProxyHandler(),
            _Http(self),
            _Https(self),
            urllib.request.HTTPErrorProcessor(),
            urllib.request.HTTPDefaultErrorHandler(),
        ):
            self.opener.add_handler(part)
        self._handles: list[socket.socket] = []
        self._timer = threading.Timer(_LONGEST_WAIT, self._cut)
        self._timer.daemon = True

    def __enter__(self) -> _Line:
        self._timer.start()
        return self

    def __exit__(self, *error: object) -> None:
        self._timer.cancel()
        for handle in self._handles:
            handle.close()

    def _cut(self) -> None:
        self.is_cut = True
        for handle in self._handles:
            with contextlib.suppress(OSError):
                handle.shutdown(socket.SHUT_RDWR)

    def connect(self, address: tuple[str, int], *options: Any) -> socket.socket:
        host, port = address
        # A proxy may be on this computer. It's the one that connects to the site.
        numbers = [host] if host in _proxies() else _numbers(host)
        problem = OSError(_TOO_SLOW)
        for number in numbers:
            if self.is_cut:
                break
            try:
                connected = socket.create_connection((number, port), *options)
            except OSError as error:
                problem = error
                continue
            # A handle of our own to hang up with, because the one we return is given up for TLS.
            self._handles.append(connected.dup())
            if self.is_cut:
                self._cut()
            return connected
        raise problem

    def made_by(self, kind: type[_Connection]) -> Callable[..., _Connection]:
        """Python's own connections, except for how they connect."""

        def make(host: str, **options: Any) -> _Connection:
            connection = kind(host, **options)
            connection._create_connection = self.connect  # type: ignore[attr-defined]
            return connection

        return make


_Connection = http.client.HTTPConnection


class _Http(urllib.request.HTTPHandler):
    def __init__(self, line: _Line) -> None:
        super().__init__()
        self._line = line

    def http_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(self._line.made_by(_Connection), req)


class _Https(urllib.request.HTTPSHandler):
    def __init__(self, line: _Line) -> None:
        super().__init__(context=_certificates())
        self._line = line

    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        make = self._line.made_by(http.client.HTTPSConnection)
        return self.do_open(make, req, context=_certificates())


@cache  # Loading them takes a while, and there are thousands of pages.
def _certificates() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.set_alpn_protocols(["http/1.1"])  # As Python does when it loads them itself.
    return context


def _numbers(host: str) -> list[str]:
    """Where on the internet a name leads: the first two addresses of each kind.

    Anyone can point the name of their website at your router. Those addresses are left out. But a
    device at home that has an address of its own on the internet looks like any other server.
    """
    found = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    numbers = dict.fromkeys(str(entry[4][0]) for entry in found)
    outside = [number for number in numbers if _is_outside(number)]
    if not outside:
        raise OSError("leads into this network")
    kept: list[str] = []
    for number in outside:
        if sum((":" in number) is (":" in other) for other in kept) < 2:
            kept.append(number)
    return kept


_IPV6_INTERNET = ipaddress.ip_network("2000::/3")
_TRANSLATED = ipaddress.ip_network("64:ff9b::/96")
"""How a network that only has IPv6 writes the older addresses: they're the last 32 bits."""


def _is_outside(number: str) -> bool:
    address = ipaddress.ip_address(number)
    if address in _TRANSLATED:
        address = ipaddress.IPv4Address(int(address) % 2**32)
    if address.version == 6 and address not in _IPV6_INTERNET:
        return False
    return address.is_global and not address.is_multicast


def _proxies() -> set[str | None]:
    """The hosts of this computer's proxies for the web, if it has any."""
    found = urllib.request.getproxies()
    addresses = [found[kind] for kind in ("http", "https") if kind in found]
    return {urllib.parse.urlsplit(a if "//" in a else f"//{a}").hostname for a in addresses}


_LONGEST_URL = 2_000
"""Browsers and servers hardly take longer ones."""


def is_public(url: str) -> bool:
    """Whether an address could be an ordinary website, not this computer or its network.

    The addresses come from public files, web pages and a model that reads them, so none is trusted.
    """
    try:
        parts = urllib.parse.urlsplit(url)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return False
    if len(url) > _LONGEST_URL:
        return False
    is_name = "." in host and not re.fullmatch(r"[\d.]+|\[?[0-9a-f:]+\]?", host)
    local = host.endswith((".local", ".internal", ".localhost", ".lan", ".home.arpa"))
    return parts.scheme in ("http", "https") and is_name and not local and port in (None, 80, 443)


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.asides: list[str] = []
        """What isn't part of the text itself, so it can't break up a quote."""
        self._hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._hidden += tag in ("script", "style")
        values = dict(attrs)
        if tag == "a" and values.get("href"):
            self.asides.append(urllib.parse.unquote(values["href"] or ""))
        if tag == "meta" and values.get("content"):
            self.asides.append(values["content"] or "")

    def handle_endtag(self, tag: str) -> None:
        self._hidden = max(0, self._hidden - (tag in ("script", "style")))

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.parts.append(data)
