"""Read the IRS's public files, keeping only the columns this project needs.

The files also hold officers' names and home addresses. Those columns are never put into a
record, so they can't reach a report, a log or a database. For the same reason, errors give
a line count and never quote a line.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import re
import zipfile
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import cache
from operator import itemgetter
from pathlib import Path
from typing import NamedTuple, TypeVar

from filed_in_time.deadlines import Month

_MAX_UNREADABLE = 1 / 10_000
"""Above this share of bad rows, assume the IRS changed the format and stop."""

ENCODING = "latin-1"


class FormatError(Exception):
    """A file isn't laid out the way this module expects."""


@dataclass
class RowCount:
    """How many rows a reader has read, and how many it had to skip."""

    read: int = 0
    unreadable: int = 0


class Filing(NamedTuple):
    """A group's latest e-Postcard (Form 990-N). The IRS file holds one per group."""

    ein: str
    tax_year: int
    year_end: Month
    terminated: bool
    website: str = ""
    """The website it gave, as a full address. Blank if it gave none that could be one."""


class Group(NamedTuple):
    """A nonprofit on the IRS's list of active ones (the EO Business Master File)."""

    ein: str
    name: str
    chapter: str
    """The second line of its name, such as "Post 12". Often blank."""
    city: str
    state: str
    group_number: str
    """Shared by a parent organization and its chapters. "0000" for a group without a parent."""
    affiliation: str
    filing_code: str
    last_return: Month | None
    """The latest tax year it filed any form for. None if it has never filed."""
    recognized: Month | None
    """When the IRS recognized its status."""
    category: str = ""
    """What kind of group it is, as an NTEE code such as A65. Often blank."""
    tax_year_ends_in: int = 0
    """The month, from 1 to 12, or 0 if the list doesn't say. A group can change it."""

    @property
    def is_chapter(self) -> bool:
        """Whether it shares a parent organization's group exemption."""
        return self.affiliation in ("7", "9")

    @property
    def is_parent(self) -> bool:
        """Whether it holds a group exemption that covers chapters."""
        return self.affiliation in ("6", "8")

    @property
    def is_small(self) -> bool:
        """Whether the IRS expects the e-Postcard from it, not a longer form."""
        return self.filing_code == "02"


class Revocation(NamedTuple):
    """One automatic loss of status. A group can have several over the years."""

    ein: str
    listed: dt.date
    reinstated: dt.date | None
    """When the group got its status back, if it did."""


Record = TypeVar("Record")
Row = Sequence[str]


def read_filings(path: Path, count: RowCount | None = None) -> Iterator[Filing]:
    """Read the latest e-Postcard of every group that has ever filed one."""

    def make(row: Row) -> Filing:
        # A name or address with a "|" in it adds a column. The checks on the two flags catch
        # that when it shifts a column used here; further right it does no harm.
        if len(row) < 26 or row[3] != "T" or row[4] not in ("T", "F"):
            raise ValueError
        return Filing(_ein(row[0]), int(row[1]), _year_end(row[6]), row[4] == "T", _website(row[7]))

    return _read(_pipe_rows(path), make, path.name, count)


def read_revocations(path: Path, count: RowCount | None = None) -> Iterator[Revocation]:
    """Read every automatic loss of status since 2010."""

    def make(row: Row) -> Revocation:
        if len(row) != 12:
            raise ValueError
        reinstated = _date(row[11]) if row[11] else None
        return Revocation(_ein(row[0]), _revocation_date(row[9]), reinstated)

    return _read(_pipe_rows(path), make, path.name, count)


def read_groups(paths: Iterable[Path], count: RowCount | None = None) -> Iterator[Group]:
    """Read the active list, from the IRS's regional files or an archived monthly copy.

    The archive drops leading zeros and writes "NA" for a blank. Both come out the same here.
    """
    for path in paths:
        with path.open(encoding=ENCODING, newline="") as file:
            yield from read_group_rows(file, path.name, count)


def read_group_rows(
    file: Iterable[str], name: str, count: RowCount | None = None
) -> Iterator[Group]:
    """Read one file of the active list, a line at a time. `name` is for error messages."""
    rows = csv.reader(file)
    header = next(rows, [])
    missing = [column for column in _GROUP_COLUMNS if column not in header]
    if missing:
        raise FormatError(f"{name}: no column named {', '.join(missing)}")
    pick = itemgetter(*map(header.index, _GROUP_COLUMNS))
    yield from _read(rows, lambda row: _group(*pick(row)), name, count)


_GROUP_COLUMNS = (
    "EIN",
    "NAME",
    "SORT_NAME",
    "CITY",
    "STATE",
    "GROUP",
    "AFFILIATION",
    "FILING_REQ_CD",
    "TAX_PERIOD",
    "RULING",
    "NTEE_CD",
    "ACCT_PD",
)


def _group(
    ein: str,
    name: str,
    chapter: str,
    city: str,
    state: str,
    number: str,
    affiliation: str,
    code: str,
    period: str,
    ruling: str,
    category: str,
    ends_in: str,
) -> Group:
    return Group(
        ein=_ein(ein),
        name=name,
        chapter=chapter,
        city=city,
        state=state,
        group_number=number.zfill(4),
        affiliation=affiliation,
        filing_code=code.zfill(2),
        last_return=_optional_month(period),
        recognized=_recognized(ruling),
        category="" if category == "NA" else category,
        tax_year_ends_in=int(ends_in) if ends_in.zfill(2) in _MONTHS else 0,
    )


_MONTHS = frozenset(f"{month:02d}" for month in range(1, 13))


def _read(
    rows: Iterable[Row], make: Callable[[Row], Record], name: str, count: RowCount | None
) -> Iterator[Record]:
    read = unreadable = 0
    for row in rows:
        try:
            record = make(row)
        except (ValueError, IndexError):
            unreadable += 1
            continue
        read += 1
        yield record
    if unreadable > read * _MAX_UNREADABLE:
        raise FormatError(f"{name}: {unreadable:,} rows of {read + unreadable:,} are unreadable")
    if count is not None:
        count.read += read
        count.unreadable += unreadable


def _pipe_rows(path: Path) -> Iterator[Row]:
    """Rows of the one text file inside an IRS zip, read without unpacking it to disk."""
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != 1:
            raise FormatError(f"{path.name}: expected one file inside, found {len(names)}")
        with archive.open(names[0]) as raw:
            for line in io.TextIOWrapper(raw, ENCODING, newline="\n"):
                stripped = line.rstrip("\r\n")
                if stripped:  # The files open and close with blank lines.
                    yield stripped.split("|")


def _ein(text: str) -> str:
    """An EIN as nine digits. Some files drop its leading zeros."""
    if not (text.isascii() and text.isdigit() and len(text) <= 9):
        raise ValueError
    return text.zfill(9)


_WEBSITE = re.compile(r"(https?://)?([a-z0-9-]+\.)+[a-z]{2,}(/\S*)?", re.IGNORECASE)


def _website(text: str) -> str:
    """A web address, or nothing. The field also holds "N/A", names and email addresses."""
    text = text.strip()
    if not _WEBSITE.fullmatch(text):
        return ""
    return text if text.lower().startswith("http") else f"https://{text}"


@cache
def _year_end(text: str) -> Month:
    """The month of a date like 12-31-2023."""
    month, _, year = text.split("-")
    return _month(int(year), int(month))


def _month(year: int, month: int) -> Month:
    if not (1 <= month <= 12 and 1900 <= year <= 2200):
        raise ValueError
    return Month(year, month)


_BLANK = ("", "NA", "0", "000000")


@cache  # Millions of rows share a few hundred dates.
def _optional_month(yyyymm: str) -> Month | None:
    if yyyymm in _BLANK:
        return None
    return _month(int(yyyymm[:-2]), int(yyyymm[-2:]))


@cache
def _recognized(yyyymm: str) -> Month | None:
    """The month of a recognition date. Some old ones have 00 there, and count as January."""
    if yyyymm in _BLANK:
        return None
    return _month(int(yyyymm[:-2]), int(yyyymm[-2:]) or 1)


_MONTH_NAMES = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


@cache
def _date(text: str) -> dt.date:
    """A date like 15-MAY-2026."""
    day, month, year = text.split("-")
    return dt.date(int(year), _MONTH_NAMES.index(month) + 1, int(day))


def _revocation_date(text: str) -> dt.date:
    """The date of a loss, corrected for the 2020 extension.

    Forms due from April 1 to July 14, 2020 became due on July 15, but the list still shows
    the old dates: https://www.irs.gov/charities-non-profits/tax-exempt-organization-search-bulk-data-downloads
    """
    date = _date(text)
    if dt.date(2020, 4, 1) <= date <= dt.date(2020, 7, 14):
        return dt.date(2020, 7, 15)
    return date
