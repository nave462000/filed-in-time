from __future__ import annotations

import datetime as dt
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
        website = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                website.requests += 1
                if website.failures:
                    self.send_error(website.failures.pop(0))
                    return
                self.send_response(200)
                self.send_header("Last-Modified", website.modified)
                self.send_header("Content-Length", str(len(website.body) + website.missing_bytes))
                self.end_headers()
                self.wfile.write(website.body)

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
    assert all(source.url.startswith("https://") for source in sources.ALL)
    assert len({source.name for source in sources.ALL}) == len(sources.ALL)
