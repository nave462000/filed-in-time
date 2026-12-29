import datetime as dt
import gzip
from pathlib import Path

import pytest
from conftest import CANARY

from filed_in_time import irs, snapshot, sources


def save(data_dir: Path) -> Path:
    file = sources.latest(sources.EPOSTCARDS, data_dir)
    return snapshot.save(irs.read_filings(file.path), file.published, data_dir)


def test_keeps_who_filed_what_and_nothing_personal(data_dir: Path) -> None:
    path = save(data_dir)
    assert path == snapshot.path_for(dt.date(2026, 12, 24), data_dir)
    text = gzip.decompress(path.read_bytes()).decode()
    assert text.splitlines()[:2] == ["ein,tax_year,year_end,terminated", "000000001,2023,2023-12,F"]
    assert len(text.splitlines()) == 11
    assert CANARY not in text


def test_the_same_filings_give_the_same_bytes(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """So a published checksum can later prove a snapshot wasn't altered."""
    first = save(data_dir).read_bytes()
    monkeypatch.setattr("time.time", lambda: 0.0)
    assert save(data_dir).read_bytes() == first
