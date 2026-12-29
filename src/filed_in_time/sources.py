"""Download public files and keep a dated copy of each.

Every copy sits in a folder named for the day it was published, such as
data/irs/epostcards/2026-12-24/. That date is the "as of" date for anything worked out from it.
"""

from __future__ import annotations

import datetime as dt
import http.client
import io
import time
import urllib.error
import urllib.request
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from filed_in_time.deadlines import Month
from filed_in_time.irs import ENCODING

_CHUNK = 1 << 20
_TRIES = 3
_USER_AGENT = "Mozilla/5.0 (compatible; downloads public data)"


class Source(NamedTuple):
    """A file published on the web."""

    name: str
    url: str
    folder: str = "irs"

    @property
    def filename(self) -> str:
        return PurePosixPath(self.url).name


class CachedFile(NamedTuple):
    """A downloaded copy and the day its publisher last changed it."""

    path: Path
    published: dt.date

    @property
    def checked(self) -> dt.datetime:
        """When we last made sure there's no newer one. Some publishers rarely change theirs."""
        return dt.datetime.fromtimestamp(self.path.stat().st_mtime, dt.UTC)


EPOSTCARDS = Source("epostcards", "https://apps.irs.gov/pub/epostcard/data-download-epostcard.zip")
REVOCATIONS = Source(
    "revocations", "https://apps.irs.gov/pub/epostcard/data-download-revocation.zip"
)
ACTIVE_LIST = tuple(
    Source(f"active-list-{region}", f"https://www.irs.gov/pub/irs-soi/eo{region}.csv")
    for region in range(1, 5)
)


def archived_list(month: Month) -> Source:
    """The active list as it stood in an earlier month, kept by the Urban Institute."""
    url = f"https://nccsdata.s3.us-east-1.amazonaws.com/raw/bmf/{month}-BMF.csv"
    return Source(f"active-list-{month}", url)


ACTIVE_LIST_JANUARY_2026 = archived_list(Month(2026, 1))
IRS = (EPOSTCARDS, REVOCATIONS, *ACTIVE_LIST, ACTIVE_LIST_JANUARY_2026)

# Who a public authority has acted against. screening.py reads these.
BARRED_IN_CALIFORNIA = Source(
    "california-may-not-operate",
    "https://oag.ca.gov/sites/all/files/agweb/pdfs/charities/reports/charities-may-not-operate.csv",
    "lists",
)
REVOKED_IN_CALIFORNIA = Source(
    "california-exemptions-revoked",
    "https://www.ftb.ca.gov/file/business/types/charities-nonprofits/Revoked-list-combined.csv",
    "lists",
)
SANCTIONED = Source(
    "treasury-sanctions", "https://www.treasury.gov/ofac/downloads/sdn.csv", "lists"
)
SANCTIONED_ALIASES = Source(
    "treasury-sanctions-aliases", "https://www.treasury.gov/ofac/downloads/alt.csv", "lists"
)
LISTS = (BARRED_IN_CALIFORNIA, REVOKED_IN_CALIFORNIA, SANCTIONED, SANCTIONED_ALIASES)


class DownloadError(Exception):
    """A file couldn't be downloaded completely."""


class MissingFileError(Exception):
    """A file hasn't been downloaded yet."""


def fetch(source: Source, data_dir: Path) -> tuple[CachedFile, bool]:
    """Return the current copy of a file, and whether it had to be downloaded."""
    for attempt in range(1, _TRIES + 1):
        try:
            return _fetch_once(source, data_dir)
        except (OSError, http.client.HTTPException, DownloadError) as error:
            gone = isinstance(error, urllib.error.HTTPError) and error.code < 500
            if gone or attempt == _TRIES:
                raise DownloadError(f"{source.url}: {error}") from error
            time.sleep(2**attempt)
    raise AssertionError("unreachable")


def _fetch_once(source: Source, data_dir: Path) -> tuple[CachedFile, bool]:
    request = urllib.request.Request(source.url, headers={"User-Agent": _USER_AGENT})  # noqa: S310
    with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
        try:
            modified = parsedate_to_datetime(response.headers["Last-Modified"])
        except ValueError as error:
            raise DownloadError("the server doesn't say when it was published") from error
        before = _newest(source, data_dir)
        if before and modified.date() < before.published:
            # Usually a server that's behind the others. But a file can also be taken back.
            raise DownloadError(
                f"there's an older version on the web now, from {modified.date()}. If "
                f"{before.path} was taken back, delete it"
            )
        path = _folder(source, data_dir) / modified.date().isoformat() / source.filename
        cached = CachedFile(path, modified.date())
        # It can change twice in a day, so our copy also has to be newer than the last change.
        if path.exists() and cached.checked >= modified:
            path.touch()
            return cached, False

        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(path.name + ".part")
        with partial.open("wb") as file:
            while chunk := response.read(_CHUNK):
                file.write(chunk)
        size, expected = partial.stat().st_size, response.headers["Content-Length"]
        if expected is not None and size != int(expected):
            raise DownloadError(f"got {size:,} of {int(expected):,} bytes")
        # Half a list would clear everyone on the other half.
        if before and size < before.path.stat().st_size / 2:
            raise DownloadError(
                f"it's less than half as big as {before.path}. If that's right, delete the old one"
            )
        # Only a complete file ever gets the final name, so its presence means it's whole.
        partial.rename(path)
        return cached, True


@contextmanager
def stream(source: Source) -> Iterator[Iterable[str]]:
    """Read a whole CSV file straight from the web, without keeping a copy."""
    request = urllib.request.Request(source.url, headers={"User-Agent": _USER_AGENT})  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            yield io.TextIOWrapper(response, ENCODING, newline="")
            # A connection that breaks off looks like the end of the file.
            if response.length:
                raise DownloadError(f"{source.url}: broke off {response.length:,} bytes early")
    except (OSError, http.client.HTTPException) as error:
        raise DownloadError(f"{source.url}: {error}") from error


def latest(source: Source, data_dir: Path) -> CachedFile:
    """The newest copy already on disk."""
    if copy := _newest(source, data_dir):
        return copy
    raise MissingFileError(f"{source.name} isn't downloaded yet. Run: filed-in-time fetch")


def _newest(source: Source, data_dir: Path) -> CachedFile | None:
    paths = _folder(source, data_dir).glob(f"????-??-??/{source.filename}")
    copies = (CachedFile(path, dt.date.fromisoformat(path.parent.name)) for path in paths)
    return max(copies, key=lambda copy: copy.published, default=None)


def _folder(source: Source, data_dir: Path) -> Path:
    return data_dir / source.folder / source.name
