"""Check that a cited page really says what it's cited for.

Plain code, not the model that made the claim. It opens the page and looks for the exact words.
"""

from __future__ import annotations

import html
import http.client
import re
import urllib.parse
import urllib.request
from collections.abc import Callable
from enum import StrEnum
from html.parser import HTMLParser

_USER_AGENT = "Mozilla/5.0 (compatible; filed-in-time; checks a citation)"
_MAX_BYTES = 3_000_000


class PageCheck(StrEnum):
    FOUND = "found on the page"
    OPENS = "the page opens"
    MISSING = "not found on the page"
    UNREADABLE = "couldn't read the page"


class PageError(Exception):
    """A page couldn't be opened, or isn't text."""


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
    """A page's text, with the addresses its links point to."""
    if not is_public(url):
        raise PageError("not a public web address")
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310
            if not is_public(response.url):
                raise PageError("sent on to an address that isn't public")
            kind = response.headers.get_content_type()
            raw = response.read(_MAX_BYTES)
            charset = response.headers.get_content_charset() or "utf-8"
    except (OSError, http.client.HTTPException, ValueError) as error:
        raise PageError(str(error)) from error
    if not kind.startswith("text/"):
        raise PageError(f"{kind} isn't a text page")
    parser = _Text()
    parser.feed(raw.decode(charset if _known(charset) else "utf-8", errors="replace"))
    return " ".join(parser.parts)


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
    return parts.scheme in ("http", "https") and is_name and not local and port in (None, 80, 443)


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
        self._hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._hidden += tag in ("script", "style")
        values = dict(attrs)
        if tag == "a" and values.get("href"):
            self.parts.append(urllib.parse.unquote(values["href"] or ""))
        if tag == "meta" and values.get("content"):
            self.parts.append(values["content"] or "")

    def handle_endtag(self, tag: str) -> None:
        self._hidden = max(0, self._hidden - (tag in ("script", "style")))

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.parts.append(data)
