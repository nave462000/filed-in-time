from __future__ import annotations

import datetime as dt
import os
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from filed_in_time import sources
from filed_in_time.sources import Source


class Website:
    """A tiny web server whose one file can change, break off early or fail."""

    def __init__(self) -> None:
        self.body = b"first version"
        self.modified = "Thu, 24 Dec 2026 10:04:16 GMT"
        self.failures: list[int] = []
        self.missing_bytes = 0
        self.requests = 0
        self.asked: list[str] = []
        self.pages: dict[str, bytes] = {}
        """What's at some addresses. The file is at all the others."""
        website = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                website.requests += 1
                website.asked.append(self.path)
                body = website.pages.get(self.path, website.body)
                if website.failures:
                    self.send_error(website.failures.pop(0))
                    return
                self.send_response(200)
                if website.modified:
                    self.send_header("Last-Modified", website.modified)
                self.send_header("Content-Length", str(len(body) + website.missing_bytes))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.source = Source("list", f"http://127.0.0.1:{self.server.server_port}/list.csv")


@pytest.fixture
def website(monkeypatch: pytest.MonkeyPatch) -> Iterator[Website]:
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setattr("filed_in_time.sources.time.sleep", lambda seconds: None)
    site = Website()
    thread = threading.Thread(target=site.server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    yield site
    site.server.shutdown()
    site.server.server_close()


def test_files_a_download_under_the_day_it_was_published(website: Website, tmp_path: Path) -> None:
    cached, downloaded = sources.fetch(website.source, tmp_path)
    assert downloaded
    assert cached.published == dt.date(2026, 12, 24)
    assert cached.path == tmp_path / "irs" / "list" / "2026-12-24" / "list.csv"
    assert cached.path.read_bytes() == b"first version"


def test_downloads_only_when_the_file_has_changed(website: Website, tmp_path: Path) -> None:
    sources.fetch(website.source, tmp_path)
    assert sources.fetch(website.source, tmp_path)[1] is False

    website.body, website.modified = b"second version", "Mon, 11 Jan 2027 09:00:00 GMT"
    cached, downloaded = sources.fetch(website.source, tmp_path)
    assert downloaded
    assert sources.latest(website.source, tmp_path) == cached
    first = tmp_path / "irs" / "list" / "2026-12-24" / "list.csv"
    assert first.read_bytes() == b"first version", "older copies are kept"
    os.utime(first, (4e9, 4e9))
    assert sources.latest(website.source, tmp_path) == cached, "a copied folder has any times"


def test_knows_when_it_last_looked_for_a_newer_copy(website: Website, tmp_path: Path) -> None:
    """Some lists change only once in a while, so the date of a copy doesn't say if it's current."""
    cached, _ = sources.fetch(website.source, tmp_path)
    then = dt.datetime(2027, 1, 24, tzinfo=dt.UTC)
    os.utime(cached.path, (then.timestamp(), then.timestamp()))
    assert sources.latest(website.source, tmp_path).checked == then
    assert not sources.fetch(website.source, tmp_path)[1]
    since = dt.datetime.now(dt.UTC) - sources.latest(website.source, tmp_path).checked
    assert abs(since) < dt.timedelta(minutes=1)


def test_finds_a_file_that_gets_a_new_name_every_day(website: Website, tmp_path: Path) -> None:
    here = website.source.url.removesuffix("/list.csv")
    source = Source("daily", f"{here}/list_{{day}}.ZIP?public", "lists", listed_at=f"{here}/names")
    website.pages = {"/names": b'["list_26362.ZIP", "list_26363.ZIP", "other_26364.ZIP"]'}
    cached, downloaded = sources.fetch(source, tmp_path)
    assert (cached.path.name, downloaded) == ("list.ZIP", True)
    assert website.asked[-1] == "/list_26363.ZIP?public"
    assert sources.latest(source, tmp_path) == cached
    website.pages = {"/names": b"We are closed"}
    with pytest.raises(sources.DownloadError, match="/names doesn't name a file"):
        sources.fetch(source, tmp_path)


def test_a_file_can_change_twice_in_a_day(website: Website, tmp_path: Path) -> None:
    cached, _ = sources.fetch(website.source, tmp_path)
    noon = dt.datetime(2026, 12, 24, 12, tzinfo=dt.UTC).timestamp()
    os.utime(cached.path, (noon, noon))
    website.body, website.modified = b"second version", "Thu, 24 Dec 2026 15:00:00 GMT"
    again, downloaded = sources.fetch(website.source, tmp_path)
    assert (again.path, downloaded) == (cached.path, True)
    assert again.path.read_bytes() == b"second version"


def test_says_so_if_the_web_has_an_older_version_than_we_do(
    website: Website, tmp_path: Path
) -> None:
    """One server may be behind the others, or the publisher has taken a file back."""
    newer, _ = sources.fetch(website.source, tmp_path)
    noon = dt.datetime(2026, 12, 24, 12, tzinfo=dt.UTC)
    os.utime(newer.path, (noon.timestamp(), noon.timestamp()))
    website.body, website.modified = b"older version", "Wed, 23 Dec 2026 10:00:00 GMT"
    with pytest.raises(sources.DownloadError, match=r"older version .* 2026-12-23.*delete it"):
        sources.fetch(website.source, tmp_path)
    assert sources.latest(website.source, tmp_path) == newer
    assert newer.checked == noon, "so nothing goes out for long if this stays that way"
    newer.path.unlink()
    assert sources.fetch(website.source, tmp_path)[0].path.read_bytes() == b"older version"


@pytest.mark.parametrize("modified", ["", "yesterday"])
def test_a_file_without_a_date_is_not_kept(website: Website, tmp_path: Path, modified: str) -> None:
    """Every message says how old its data is, so somebody has to know."""
    website.modified = modified
    with pytest.raises(sources.DownloadError, match="doesn't say when it was published"):
        sources.fetch(website.source, tmp_path)


@pytest.mark.parametrize("day", ["Thu, 24 Dec 2099", "Fri, 25 Dec 2026"])
def test_half_a_file_does_not_replace_a_whole_one(
    website: Website, tmp_path: Path, day: str
) -> None:
    website.body = b"0123456789"
    cached, _ = sources.fetch(website.source, tmp_path)
    website.body, website.modified = b"0123", f"{day} 15:00:00 GMT"
    with pytest.raises(sources.DownloadError, match=r"less than half as big as .*2026-12-24"):
        sources.fetch(website.source, tmp_path)
    assert sources.latest(website.source, tmp_path) == cached
    assert cached.path.read_bytes() == b"0123456789"
    website.body = b"01234"
    assert sources.fetch(website.source, tmp_path)[1]


def test_a_download_that_breaks_off_is_not_mistaken_for_a_whole_file(
    website: Website, tmp_path: Path
) -> None:
    website.missing_bytes = 100
    with pytest.raises(sources.DownloadError):
        sources.fetch(website.source, tmp_path)
    with pytest.raises(sources.MissingFileError, match="filed-in-time fetch"):
        sources.latest(website.source, tmp_path)


def test_retries_when_the_server_is_busy(website: Website, tmp_path: Path) -> None:
    website.failures = [503, 503]
    assert sources.fetch(website.source, tmp_path)[1]
    assert website.requests == 3


def test_gives_up_at_once_when_the_file_is_gone(website: Website, tmp_path: Path) -> None:
    website.failures = [404, 404, 404]
    with pytest.raises(sources.DownloadError, match="404"):
        sources.fetch(website.source, tmp_path)
    assert website.requests == 1


def test_reads_a_file_straight_from_the_web(website: Website) -> None:
    website.body = b"EIN,NAME\n1,CAF\xc9\n"
    with sources.stream(website.source) as lines:
        assert list(lines) == ["EIN,NAME\n", "1,CAFÉ\n"]


def test_a_stream_that_breaks_off_is_not_mistaken_for_a_whole_file(website: Website) -> None:
    website.missing_bytes = 100
    with (
        pytest.raises(sources.DownloadError, match="100 bytes early"),
        sources.stream(website.source) as lines,
    ):
        list(lines)


def test_a_stream_that_cannot_open_says_why(website: Website) -> None:
    website.failures = [404]
    with pytest.raises(sources.DownloadError, match="404"), sources.stream(website.source):
        pass


def test_every_real_source_uses_https() -> None:
    everything = (*sources.IRS, *sources.LISTS)
    assert all(source.url.startswith("https://") for source in everything)
    assert len({source.name for source in everything}) == len(everything)
    assert [source.listed_at[:16] for source in everything if "{day}" in source.url] == [
        "https://sam.gov/"
    ]
    assert not any(set("{}?%") & set(source.filename) for source in everything)
