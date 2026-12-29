from __future__ import annotations

import codecs
import socket
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from web_server import WebServer, page, sent_on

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


@pytest.mark.parametrize("error", [PageError("404"), RecursionError("a page that breaks us")])
def test_says_so_when_a_page_cannot_be_read(error: Exception) -> None:
    """Whatever goes wrong. The answer that cites the page is paid for, so it mustn't be lost."""

    def broken(url: str) -> str:
        raise error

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
        ("http://[broken", False),
        ("https://garden.example:x/", False),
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


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[WebServer]:
    """Every website is on this server, which the program takes for one on the internet."""
    yield from serving(WebServer(), monkeypatch)


@pytest.fixture
def secure_server(
    certificate: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> Iterator[WebServer]:
    """The same, for https://garden.example."""
    monkeypatch.setenv("SSL_CERT_FILE", str(certificate[0]))
    pages._certificates.cache_clear()
    yield from serving(WebServer(certificate), monkeypatch)
    pages._certificates.cache_clear()


def serving(server: WebServer, monkeypatch: pytest.MonkeyPatch) -> Iterator[WebServer]:
    connect = socket.create_connection

    def redirected(address: tuple[str, int], *options: Any) -> socket.socket:
        return connect(("127.0.0.1", server.port), *options)

    monkeypatch.setattr(socket, "create_connection", redirected)
    yield server
    server.close()


@pytest.mark.parametrize(
    ("kind", "body"),
    [
        ("text/html; charset=latin-1", "Café".encode("latin-1")),
        ("text/html; charset=nonsense", "Café".encode()),
        ("application/xml", "Café".encode()),
        ("text/html; charset=latin-1", codecs.BOM_UTF8 + "Café".encode()),
    ],
)
def test_reads_pages_in_whatever_way_they_are_written(
    server: WebServer, kind: str, body: bytes
) -> None:
    server.answers["garden.example/"] = page(body, kind)
    assert pages.download("http://garden.example/").html == "Café"


@pytest.mark.parametrize("charset", ["punycode", "idna", "undefined", "utf-7", "unicode_escape"])
def test_reads_no_encoding_that_browsers_do_not_know(server: WebServer, charset: str) -> None:
    """Python knows more. Some of those take hours, or give half a character that can't be saved."""
    body = "Café +2AA- \\ud800" + "a" * 200_000
    server.answers["garden.example/"] = page(body, f"text/html; charset={charset}")
    started = time.perf_counter()
    assert pages.download("http://garden.example/").html == body
    assert time.perf_counter() - started < 5


@pytest.mark.parametrize("charset", ["iso-8859-12", "windows-1259"])
def test_an_encoding_that_nobody_has_is_no_problem(server: WebServer, charset: str) -> None:
    server.answers["garden.example/"] = page("Café", f"text/html; charset={charset}")
    assert pages.download("http://garden.example/").html == "Café"


def test_a_header_never_chooses_how_it_is_read_itself(server: WebServer) -> None:
    """There's a long way to write an encoding, in an encoding of its own. That could take hours."""
    asked = []

    def note(name: str) -> None:
        asked.append(name)

    codecs.register(note)
    try:
        for kind in ("charset*=made-up''utf-8", "charset*0*=made-up''utf; charset*1*=-8"):
            server.answers["garden.example/"] = page("Café", f"text/html; {kind}")
            assert pages.download("http://garden.example/").html == "Café"
    finally:
        codecs.unregister(note)
    assert asked == []


def test_an_encoding_with_a_nul_in_it_is_no_problem(server: WebServer) -> None:
    server.answers["garden.example/"] = [
        b'HTTP/1.1 200 OK\r\nContent-Type: text/html; charset="a\0b"\r\n\r\nWelcome'
    ]
    assert pages.download("http://garden.example/").html == "Welcome"


def test_a_picture_is_not_a_page(server: WebServer) -> None:
    server.answers["garden.example/"] = page(b"", "image/png")
    with pytest.raises(PageError, match="isn't a text page") as error:
        pages.download("http://garden.example/")
    assert error.value.status == 200, "a server did answer"


def test_rules_for_programs_are_read_whatever_the_server_calls_them(server: WebServer) -> None:
    server.answers["garden.example/robots.txt"] = page("Disallow: /", "application/octet-stream")
    assert pages.download("http://garden.example/robots.txt").html == "Disallow: /"


def test_says_what_a_server_answered(server: WebServer) -> None:
    with pytest.raises(PageError, match="404") as error:
        pages.download("http://garden.example/gone")
    assert error.value.status == 404


@pytest.mark.parametrize(
    ("answer", "may_pass"),
    [
        ([b"HTTP/1.1 500 Oops\r\n\r\n"], True),
        ([b"HTTP/1.1 429 Slow down\r\n\r\n"], True),
        ([b"HTTP/1.1 404 Not Found\r\n\r\n"], False),
        ([b"HTTP/1.1 403 Forbidden\r\n\r\n"], False),
        (page(b"", "image/png"), False),
        ([], True),  # It hangs up.
    ],
)
def test_knows_what_may_work_another_time(
    server: WebServer, answer: list[bytes], may_pass: bool
) -> None:
    server.answers["garden.example/"] = answer
    with pytest.raises(PageError) as error:
        pages.download("http://garden.example/")
    assert error.value.may_pass is may_pass


def test_an_impossible_address_will_not_work_another_time() -> None:
    with pytest.raises(PageError) as error:
        pages.download("http://the garden.example/")
    assert not error.value.may_pass


@pytest.mark.parametrize("link", ["/über uns?q=ä#team", "/%C3%BCber%20uns?q=%C3%A4"])
def test_opens_an_address_with_accents_and_spaces(server: WebServer, link: str) -> None:
    server.answers["garden.example/%C3%BCber%20uns?q=%C3%A4"] = page("Hallo")
    assert pages.download(f"http://garden.example{link}").html == "Hallo"


def test_follows_a_site_that_has_moved(server: WebServer) -> None:
    server.answers = {
        "garden.example/": sent_on("start"),
        "garden.example/start": sent_on("http://www.garden.example/über uns#top"),
        "www.garden.example/%C3%BCber%20uns": page("Welcome"),
    }
    moved = pages.download("http://garden.example/")
    assert moved[:2] == ("http://www.garden.example/%C3%BCber%20uns", "Welcome")


@pytest.mark.parametrize(
    ("to", "why"),
    [
        ("http://192.168.1.1/admin", "not a public web address"),
        ("file:///etc/passwd", "not a public web address"),
        ("http://[broken", "makes no sense"),
        (f"/{'a' * 2_000}", "not a public web address"),
        ("/", "without end"),
    ],
)
def test_does_not_follow_just_any_redirect(server: WebServer, to: str, why: str) -> None:
    """An endless address would make every link on its page as long, and fill the memory."""
    server.answers["garden.example/"] = sent_on(to)
    with pytest.raises(PageError, match=why) as error:
        pages.download("http://garden.example/")
    assert error.value.status is None, "nobody can say what's there"
    assert set(server.asked) == {"garden.example/"}


def test_one_answer_can_be_where_to_go_instead(server: WebServer) -> None:
    server.answers["garden.example/"] = sent_on("start")
    answer = pages.open_once("http://garden.example/")
    assert answer == ("http://garden.example/", "", "http://garden.example/start")
    assert server.asked == ["garden.example/"]


@pytest.mark.parametrize(
    ("header", "seconds"),
    [("", 0), ("Retry-After: 120", 120), ("Retry-After: Thu, 31 Dec 2026 00:00:00 GMT", 0)],
)
def test_says_how_long_a_busy_server_wants_to_be_left_alone(
    server: WebServer, header: str, seconds: float
) -> None:
    head = "".join(f"{line}\r\n" for line in ("HTTP/1.1 429 Too Many Requests", header) if line)
    server.answers["garden.example/"] = [f"{head}\r\n".encode()]
    with pytest.raises(PageError) as error:
        pages.open_once("http://garden.example/")
    assert (error.value.status, error.value.retry_after) == (429, seconds)


def slowly(*pieces: bytes) -> Iterator[bytes]:
    """These pieces, and then a byte now and then for as long as anyone listens."""
    yield from pieces
    while True:
        time.sleep(0.01)
        yield b"x"


ENDLESS = {
    "headers": [b"HTTP/1.1 200 OK\r\nX-Slow: "],
    "body": [b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n"],
}


@pytest.mark.parametrize("part", ENDLESS)
def test_does_not_wait_forever_for_a_page_that_trickles_in(
    server: WebServer, monkeypatch: pytest.MonkeyPatch, part: str
) -> None:
    monkeypatch.setattr(pages, "_LONGEST_WAIT", 0.2)
    server.answers["garden.example/"] = slowly(*ENDLESS[part])
    with pytest.raises(PageError, match="too long") as error:
        pages.download("http://garden.example/")
    assert error.value.may_pass


@pytest.mark.parametrize("part", ENDLESS)
def test_not_on_a_secure_connection_either(
    secure_server: WebServer, monkeypatch: pytest.MonkeyPatch, part: str
) -> None:
    """Python hands the connection over for encryption, so hanging up needs a handle of its own."""
    monkeypatch.setattr(pages, "_LONGEST_WAIT", 0.5)
    secure_server.answers["garden.example/"] = slowly(*ENDLESS[part])
    with pytest.raises(PageError, match="too long"):
        pages.download("https://garden.example/")


def test_opens_a_secure_page(secure_server: WebServer) -> None:
    secure_server.answers["garden.example/"] = page("Welcome")
    assert pages.download("https://garden.example/").html == "Welcome"


def test_leaves_nothing_behind(server: WebServer, monkeypatch: pytest.MonkeyPatch) -> None:
    """One run opens thousands of pages."""
    lines = []

    class Remembered(pages._Line):
        def __init__(self) -> None:
            super().__init__()
            lines.append(self)

    monkeypatch.setattr(pages, "_Line", Remembered)
    server.answers["garden.example/"] = page("Welcome")
    pages.download("http://garden.example/")
    (line,) = lines
    assert [handle.fileno() for handle in line._handles] == [-1]
    assert line._timer.finished.is_set()


def test_never_reads_the_page_that_sends_it_on(server: WebServer) -> None:
    """It could be endless, and nobody would ever see it."""
    server.answers = {
        "garden.example/": slowly(b"HTTP/1.1 302 Found\r\nLocation: /start\r\n\r\n"),
        "garden.example/start": page("Welcome"),
    }
    started = time.perf_counter()
    assert pages.download("http://garden.example/").html == "Welcome"
    assert time.perf_counter() - started < 5


GLOBAL_6 = "2606:4700::"


@pytest.mark.parametrize(
    ("found", "kept"),
    [
        (["203.0.114.7"], ["203.0.114.7"]),
        (["127.0.0.1", "203.0.114.7", "10.0.0.8", "fe80::1%1"], ["203.0.114.7"]),
        # A name can stand for dozens of addresses that never answer.
        ([f"203.0.114.{n}" for n in range(9)], ["203.0.114.0", "203.0.114.1"]),
        (
            [*(f"{GLOBAL_6}{n}" for n in range(1, 5)), "203.0.114.7"],
            [f"{GLOBAL_6}1", f"{GLOBAL_6}2", "203.0.114.7"],
        ),
    ],
)
def test_connects_to_a_few_addresses_on_the_internet(
    monkeypatch: pytest.MonkeyPatch, found: list[str], kept: list[str]
) -> None:
    look_up(monkeypatch, found)
    assert pages._numbers("garden.example") == kept


@pytest.mark.parametrize(
    ("number", "is_outside"),
    [
        ("64:ff9b::cb00:7207", True),  # 203.0.114.7, as some phone networks write it.
        ("64:ff9b::c0a8:101", False),  # 192.168.1.1, in the same way.
        ("::ffff:192.168.1.1", False),
        ("::127.0.0.1", False),
        ("fec0::1", False),
        ("fd00::1", False),
        ("224.0.0.1", False),
        ("ff0e::1", False),
        ("100.64.0.1", False),
    ],
)
def test_knows_the_odd_ways_of_writing_an_address(number: str, is_outside: bool) -> None:
    """Python calls some of these global."""
    assert pages._is_outside(number) is is_outside


def look_up(monkeypatch: pytest.MonkeyPatch, numbers: list[str]) -> None:
    """Let every name stand for these addresses."""
    found = [(0, 0, 0, "", (number, 0)) for number in numbers]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **options: found)


@pytest.mark.parametrize(
    "proxies", [{}, {"no": "garden.example"}, {"all": "http://garden.example"}]
)
def test_a_name_that_leads_into_this_network_is_not_opened(
    monkeypatch: pytest.MonkeyPatch, server: WebServer, proxies: dict[str, str]
) -> None:
    """Anyone can point a website's name at your router. Not every proxy setting is for the web."""
    look_up(monkeypatch, ["127.0.0.1", "192.168.1.1"])
    monkeypatch.setattr(urllib.request, "getproxies", lambda: proxies)
    with pytest.raises(PageError, match="leads into this network"):
        pages.download("http://garden.example/")
    assert not server.asked


def test_tries_the_next_address_if_one_does_not_answer(
    monkeypatch: pytest.MonkeyPatch, server: WebServer
) -> None:
    connect, tried = socket.create_connection, []

    def first_is_dead(address: tuple[str, int], *options: Any) -> socket.socket:
        tried.append(address[0])
        if len(tried) == 1:
            raise OSError("timed out")
        return connect(address, *options)

    monkeypatch.setattr(pages, "_numbers", lambda host: ["203.0.114.7", "203.0.114.8"])
    monkeypatch.setattr(socket, "create_connection", first_is_dead)
    server.answers["garden.example/"] = page("Welcome")
    assert pages.download("http://garden.example/").html == "Welcome"
    assert tried == ["203.0.114.7", "203.0.114.8"]


def test_connecting_counts_towards_the_minute(
    monkeypatch: pytest.MonkeyPatch, server: WebServer
) -> None:
    tried = []

    def dead(address: tuple[str, int], *options: Any) -> socket.socket:
        tried.append(address[0])
        time.sleep(0.2)
        raise OSError("timed out")

    look_up(monkeypatch, ["203.0.114.7", "203.0.114.8", f"{GLOBAL_6}1", f"{GLOBAL_6}2"])
    monkeypatch.setattr(socket, "create_connection", dead)
    monkeypatch.setattr(pages, "_LONGEST_WAIT", 0.1)
    with pytest.raises(PageError, match="too long"):
        pages.download("http://garden.example/")
    assert len(tried) == 1


@pytest.mark.parametrize("proxy", ["http://127.0.0.1:{}", "127.0.0.1:{}"])
def test_a_proxy_may_be_on_this_network(
    monkeypatch: pytest.MonkeyPatch, server: WebServer, proxy: str
) -> None:
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {"http": proxy.format(server.port)})
    server.answers["garden.example/"] = page("Welcome")
    assert pages.download("http://garden.example/").html == "Welcome"


@pytest.mark.parametrize(
    "url", ["https://a..b.example/", "http://[broken", f"http://{'x' * 70}.example"]
)
def test_an_address_that_makes_no_sense_cannot_be_read(url: str) -> None:
    """Claude's answers can have one, and that mustn't lose us the answer."""
    assert pages.check(url, "words") is PageCheck.UNREADABLE
