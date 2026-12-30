"""Open public web pages, and check that a cited one really says what it's cited for.

Plain code, not the model that made the claim. It opens the page and looks for the exact words.
"""

from __future__ import annotations

import html
import http.client
import ipaddress
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from enum import StrEnum
from html.parser import HTMLParser
from typing import IO, NamedTuple

_USER_AGENT = "Mozilla/5.0 (compatible; looks for a nonprofit's public contact)"
_MAX_BYTES = 3_000_000
_LONGEST_READ = 60
"""Seconds. The timeout only covers a server that has gone quiet."""


class PageCheck(StrEnum):
    FOUND = "found on the page"
    OPENS = "the page opens"
    MISSING = "not found on the page"
    UNREADABLE = "couldn't read the page"


class PageError(Exception):
    """A page couldn't be opened, or isn't text."""

    def __init__(self, reason: str, status: int | None = None) -> None:
        super().__init__(reason)
        self.status = status
        """What the server answered, such as 404. None if no server did."""


def check(url: str, wanted: str, fetch: Callable[[str], str] | None = None) -> PageCheck:
    """Look for a quote, email address or phone number on a page."""
    try:
        page = (fetch or read_page)(url)
    except PageError:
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
    """Where it was in the end, after any redirects."""
    html: str


def download(url: str, timeout: float = 20) -> Download:
    """A page as its server sends it."""
    if not is_public(url):
        raise PageError("not a public web address")
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})  # noqa: S310
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            kind = response.headers.get_content_type()
            if not kind.startswith("text/") and not kind.endswith("xml"):
                raise PageError(f"{kind} isn't a text page", response.status)
            raw = _read(response)
            charset = response.headers.get_content_charset() or "utf-8"
            url = response.url
    except urllib.error.HTTPError as error:
        raise PageError(str(error), error.code) from error
    except (OSError, http.client.HTTPException, ValueError) as error:
        raise PageError(str(error)) from error
    return Download(url, raw.decode(charset if _known(charset) else "utf-8", errors="replace"))


def _read(response: http.client.HTTPResponse) -> bytes:
    """The start of a page. A server that sends it a drop at a time doesn't get to hold us up."""
    raw, started = b"", time.monotonic()
    while len(raw) < _MAX_BYTES and (chunk := response.read1(_MAX_BYTES - len(raw))):
        raw += chunk
        if time.monotonic() - started > _LONGEST_READ:
            raise PageError("the page takes too long to arrive", response.status)
    return raw


class _PublicOnly(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to another public website."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        if not is_public(newurl):
            raise PageError("sent on to an address that isn't public", code)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_PublicOnly)


def is_public(url: str) -> bool:
    """Whether an address is an ordinary website, not this computer or its network.

    The addresses come from a model that reads untrusted pages, so they aren't trusted either.
    """
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    is_name = "." in host and not re.fullmatch(r"[\d.]+|\[?[0-9a-f:]+\]?", host)
    local = host.endswith((".local", ".internal", ".localhost", ".lan", ".home.arpa"))
    try:
        port = parts.port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not is_name or local or port not in (None, 80, 443):
        return False
    return _leads_outside(host)


def _leads_outside(host: str) -> bool:
    """Whether a name stands for a computer on the internet. Anyone can point theirs at yours."""
    if urllib.request.getproxies():
        return True  # The proxy looks names up itself, and may be the only one that can.
    return all(ipaddress.ip_address(number).is_global for number in _numbers(host))


def _numbers(host: str) -> list[str]:
    """The addresses a name stands for. None if it leads nowhere, so opening it fails anyway."""
    try:
        return [str(address[0]) for *_, address in socket.getaddrinfo(host, None)]
    except OSError:
        return []


def _known(charset: str) -> bool:
    try:
        "".encode(charset)
    except LookupError:
        return False
    return True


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
