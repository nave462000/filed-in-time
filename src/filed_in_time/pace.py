"""How soon groups that are about to lose their status file without any help.

The test in docs/test-plan.md compares two halves in mid-April. How many groups it needs depends on
how many would have filed by then anyway. The monthly copies of the active list show that for
earlier years.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Sequence
from typing import NamedTuple

from filed_in_time import irs, sources
from filed_in_time.backtest import was_at_risk
from filed_in_time.deadlines import Month
from filed_in_time.irs import Group

MONTHS = (3, 4, 5, 6, 7, 12)
"""The lists to look at. The one for February is still the same as January's."""


class Pace(NamedTuple):
    """How one year's groups did, by the date of each list."""

    year: int
    groups: int
    filed: tuple[tuple[dt.date, int], ...]


def measure(year: int, months: Sequence[int] = MONTHS) -> Pace:
    """Follow the single groups that were due to lose their status in May of a year."""
    last_filed = Month(year - 4, 12)
    batch = {
        group.ein
        for group in _read(Month(year, 1))
        if was_at_risk(group, last_filed) and not group.is_chapter
    }
    filed = []
    for month in months:
        count = sum(
            group.ein in batch and group.last_return is not None and group.last_return > last_filed
            for group in _read(Month(year, month))
        )
        filed.append((dt.date(year, month, 1), count))
    return Pace(year, len(batch), tuple(filed))


def _read(month: Month) -> Iterable[Group]:
    source = sources.archived_list(month)
    with sources.stream(source) as file:
        yield from irs.read_group_rows(file, source.filename)


def to_markdown(paces: Sequence[Pace]) -> str:
    years = [str(pace.year) for pace in paces]
    rows = []
    for same_month in zip(*(pace.filed for pace in paces), strict=True):
        day = same_month[0][0]
        shares = [
            f"{count / pace.groups:.1%}" for pace, (_, count) in zip(paces, same_month, strict=True)
        ]
        rows.append(f"| {day:%B} 1 | {' | '.join(shares)} |")
    return "\n".join(
        [
            "# How soon groups file without any help",
            "",
            "Single groups that were due to lose their status in May, and the share that had filed "
            "something by each month's list. From the archived monthly copies of the IRS's active "
            "list. No group is named here, on purpose.",
            "",
            f"| By the list of | {' | '.join(years)} |",
            f"| --- |{' ---: |' * len(years)}",
            *rows,
            f"| Groups | {' | '.join(f'{pace.groups:,}' for pace in paces)} |",
            "",
            "These lists run weeks behind, so each share is of filings made some time before.",
            "",
        ]
    )
