from __future__ import annotations

import http.client
import io
import time
import urllib.request
from email.message import Message
from typing import Any, cast

import pytest

from filed_in_time import pages
from filed_in_time.pages import PageCheck, PageError

PAGE = """Join us!  The Garden Club
meets on “first Tuesdays” — call (510) 555-0100. hello@garden.example"""


@pytest.mark.parametrize(
    "wanted",
    [
        "the garden club meets",
        'meets on "first Tuesdays" - call',
        "HELLO@garden.example",
        "510-555-0100",
        "+1 510.555.0100",
    ],
)
def test_finds_a_faithful_quote_whatever_its_spacing_and_punctuation(wanted: str) -> None:
    assert pages.check("https://garden.example", wanted, lambda url: PAGE) is PageCheck.FOUND


@pytest.mark.parametrize(
    "wanted", ["The Garden Club meets on Mondays", "help@garden.example", "510-555-0199"]
)
def test_notices_words_that_are_not_there(wanted: str) -> None:
    assert pages.check("https://garden.example", wanted, lambda url: PAGE) is PageCheck.MISSING


def test_says_so_when_a_page_cannot_be_read() -> None:
    def broken(url: str) -> str:
        raise PageError("404")

    assert pages.check("https://garden.example", "x", broken) is PageCheck.UNREADABLE


@pytest.mark.parametrize(
    ("url", "public"),
    [
        ("https://garden.example/contact", True),
        ("http://garden.example", True),
        ("https://garden.example:443/", True),
        ("http://localhost:8000/", False),
        ("http://127.0.0.1/", False),
        ("http://[::1]/", False),
        ("http://192.168.1.1/admin", False),
        ("http://printer.local/", False),
        ("https://garden.example:8000/", False),
        ("file:///etc/passwd", False),
        ("ftp://garden.example/", False),
        ("not a url", False),
    ],
)
def test_opens_only_ordinary_websites(url: str, public: bool) -> None:
    """The addresses come from a model that reads untrusted pages."""
    assert pages.is_public(url) is public


HTML = """<meta name="description" content="A club for gardeners"><script>var hidden = 1</script>
<p>Write to <a href="mailto:hello@garden.example?subject=Hi">our secretary</a> any time</p>"""


@pytest.mark.parametrize(
    ("wanted", "found"),
    [
        ("Write to our secretary any time", True),
        ("hello@garden.example", True),
        ("A club for gardeners", True),
        ("var hidden = 1", False),
    ],
)
def test_reads_text_and_link_targets_but_not_scripts(
    monkeypatch: pytest.MonkeyPatch, wanted: str, found: bool
) -> None:
    """A link's address doesn't break up the sentence it's in."""
    monkeypatch.setattr(pages, "download", lambda url: pages.Download(url, HTML))
    check = pages.check("https://garden.example", wanted)
    assert check is (PageCheck.FOUND if found else PageCheck.MISSING)


@pytest.mark.parametrize(
    ("number", "public"), [("203.0.114.7", True), ("127.0.0.1", False), ("10.0.0.8", False)]
)
def test_a_name_that_leads_to_this_network_is_not_opened(
    monkeypatch: pytest.MonkeyPatch, number: str, public: bool
) -> None:
    """Anyone can point a website's name at your router."""
    monkeypatch.setattr(urllib.request, "getproxies", dict)
    monkeypatch.setattr(pages, "_numbers", lambda host: ["203.0.114.7", number])
    assert pages.is_public("https://garden.example") is public


class Response(io.BytesIO):
    """What a server sends back."""

    status = 200
    url = "https://garden.example/"

    def __init__(self, body: bytes, kind: str) -> None:
        super().__init__(body)
        self.headers = Message()
        self.headers["Content-Type"] = kind


def serve(monkeypatch: pytest.MonkeyPatch, response: Response) -> None:
    monkeypatch.setattr(pages._OPENER, "open", lambda request, timeout: response)


@pytest.mark.parametrize(
    ("kind", "body"),
    [
        ("text/html; charset=latin-1", "Café".encode("latin-1")),
        ("text/html; charset=nonsense", "Café".encode()),
        ("application/xml", "Café".encode()),
    ],
)
def test_reads_pages_in_whatever_way_they_are_written(
    monkeypatch: pytest.MonkeyPatch, kind: str, body: bytes
) -> None:
    serve(monkeypatch, Response(body, kind))
    assert pages.download("https://garden.example").html == "Café"


def test_a_picture_is_not_a_page(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, Response(b"", "image/png"))
    with pytest.raises(PageError, match="isn't a text page") as error:
        pages.download("https://garden.example")
    assert error.value.status == 200, "a server did answer"


def test_does_not_wait_forever_for_a_page_that_trickles_in(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter(range(0, 1000, 25))
    monkeypatch.setattr(time, "monotonic", lambda: next(clock))

    class Trickle(Response):
        def read1(self, size: int | None = -1) -> bytes:
            return b"x"

    serve(monkeypatch, Trickle(b"", "text/html"))
    with pytest.raises(PageError, match="too long"):
        pages.download("https://garden.example")


def test_never_follows_a_redirect_into_this_network() -> None:
    request = urllib.request.Request("https://garden.example")
    headers = cast(http.client.HTTPMessage, Message())
    follow: Any = pages._PublicOnly().redirect_request
    with pytest.raises(PageError, match="isn't public"):
        follow(request, io.BytesIO(), 302, "Found", headers, "http://192.168.1.1/admin")
    assert follow(request, io.BytesIO(), 302, "Found", headers, "https://www.garden.example")
