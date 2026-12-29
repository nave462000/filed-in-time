from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

import pytest
from made_up import chapter, group, write_list
from test_outreach import run

from filed_in_time import pace, sources
from filed_in_time.deadlines import Month
from filed_in_time.sources import Source

BEFORE, AFTER = Month(2022, 12), Month(2025, 12)


@pytest.fixture
def archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Monthly lists in which one group files in March, one in May and one leaves."""

    def at(month: int) -> list[object]:
        return [
            group(1, last_return=AFTER if month >= 3 else BEFORE),
            group(2, last_return=AFTER if month >= 5 else BEFORE),
            group(3, last_return=BEFORE),
            *([group(4, last_return=BEFORE)] if month < 4 else []),
            chapter(5, last_return=AFTER if month >= 3 else BEFORE),
            group(6, last_return=Month(2023, 12)),
            group(7, last_return=AFTER if month >= 3 else BEFORE, filing_code="01"),
        ]

    paths = {
        source.name: write_list(tmp_path, source, "2026-01-01", at(month))  # type: ignore[arg-type]
        for month in (1, *pace.MONTHS)
        for source in [sources.archived_list(Month(2026, month))]
    }

    @contextmanager
    def stream(source: Source) -> Iterator[TextIO]:
        with paths[source.name].open(encoding="latin-1", newline="") as file:
            yield file

    monkeypatch.setattr(sources, "stream", stream)


@pytest.mark.usefixtures("archive")
def test_follows_the_single_small_groups_that_were_due_that_may() -> None:
    result = pace.measure(2026)
    assert result.groups == 4, "not the chapter, the bigger group or the one due a year later"
    assert [count for _, count in result.filed] == [1, 1, 2, 2, 2, 2]


@pytest.mark.usefixtures("archive")
def test_prints_shares_and_names_no_one(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run(tmp_path, "pace", "--years", "2026")
    output = capsys.readouterr().out
    assert "| By the list of | 2026 |" in output
    assert "| April 1 | 25.0% |" in output
    assert "| May 1 | 50.0% |" in output
    assert "| Groups | 4 |" in output
    assert "EXAMPLE" not in output
