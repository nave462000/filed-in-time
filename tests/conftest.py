"""Lay the made-up fixture files out the way `filed-in-time fetch` stores the real ones."""

from __future__ import annotations

import datetime as dt
import shutil
import zipfile
from pathlib import Path

import pytest

from filed_in_time import sources

SENT_AT = "2027-01-05T17:00:00+00:00"
FIXTURES = Path(__file__).parent / "fixtures"
CANARY = "CANARY"
"""Marks every made-up officer name and street address. It must never leave the IRS files."""


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> dt.date:
    """Stop the clock on January 5, 2027, so no test depends on the day it runs."""
    today = dt.datetime.fromisoformat(SENT_AT).date()
    monkeypatch.setattr("filed_in_time.store._now", lambda: SENT_AT)
    monkeypatch.setattr("filed_in_time.cli._today", lambda: today)
    return today


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """A data folder holding one version of each file."""
    data = tmp_path / "data"
    _zipped("epostcards.txt", sources.EPOSTCARDS, "2026-12-24", data)
    _zipped("revocations.txt", sources.REVOCATIONS, "2026-12-08", data)
    _copied("archived-list.csv", sources.ACTIVE_LIST_JANUARY_2026, "2026-01-01", data)
    _copied("active-list.csv", sources.ACTIVE_LIST[0], "2026-12-07", data)
    for region in sources.ACTIVE_LIST[1:]:
        target = _place(region, "2026-12-07", data)
        header = (FIXTURES / "active-list.csv").read_text("latin-1").splitlines()[0]
        target.write_text(header + "\n", "latin-1")
    return data


def _place(source: sources.Source, published: str, data: Path) -> Path:
    target = data / "irs" / source.name / published / source.filename
    target.parent.mkdir(parents=True)
    return target


def _zipped(fixture: str, source: sources.Source, published: str, data: Path) -> None:
    with zipfile.ZipFile(_place(source, published, data), "w") as archive:
        archive.write(FIXTURES / fixture, fixture)


def _copied(fixture: str, source: sources.Source, published: str, data: Path) -> None:
    shutil.copy(FIXTURES / fixture, _place(source, published, data))
