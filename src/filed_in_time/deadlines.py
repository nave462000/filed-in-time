"""When a group that has stopped filing loses its tax-exempt status.

A small nonprofit's yearly form is due on the 15th day of the fifth month after its tax
year ends. Missing three in a row ends its status automatically, on the third due date.

https://www.irs.gov/charities-non-profits/automatic-revocation-of-exemption
"""

from __future__ import annotations

import datetime as dt
from functools import cache
from typing import NamedTuple

_SATURDAY, _SUNDAY = 5, 6


class Month(NamedTuple):
    """A calendar month, usually the one a tax year ends in. Months sort by date."""

    year: int
    month: int

    def __str__(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"

    def plus(self, months: int) -> Month:
        years, month = divmod(self.month - 1 + months, 12)
        return Month(self.year + years, month + 1)


class Deadline(NamedTuple):
    """A due date, in the two forms this project needs."""

    listed: dt.date
    """Always the 15th. The IRS revocation list shows this date, even when it's a Saturday."""

    due: dt.date
    """The listed date moved past weekends and holidays. The one to tell people."""


def filing_deadline(year_end: Month) -> Deadline:
    """When the form for the tax year ending in this month is due."""
    due_month = year_end.plus(5)
    listed = dt.date(due_month.year, due_month.month, 15)
    return Deadline(listed, _next_business_day(listed))


@cache  # A million filings share a few hundred year ends.
def loss_deadline(last_filed: Month, ends_in: int = 0) -> Deadline:
    """When a group loses its status if it files nothing after the tax year ending then.

    `ends_in` is the month in which its tax years end now, or 0 for the same one as before. The IRS
    goes by the year in which a tax year begins, so the third one missed begins three years after
    the last one filed for. docs/data.md shows how often that names the right day.
    """
    month = ends_in or last_filed.month
    begins = last_filed.plus(-11).year + 3
    return filing_deadline(Month(begins if month == 12 else begins + 1, month))


@cache
def day_to_give(last_filed: Month, ends_in: int, as_of: dt.date) -> dt.date:
    """The day to name in a message, from files that show how things stood `as_of` a day.

    A group that has changed its tax year has two possible days: the one by the rule, and the one
    by the month it ended in then. If the second is earlier, it's named as long as it can still
    come, because filing too early costs nothing. If it's later, it was hardly ever right.
    """
    rule, other = loss_deadline(last_filed, ends_in).due, loss_deadline(last_filed).due
    return other if as_of <= other < rule else rule


def forms_missed(last_filed: Month, ends_in: int, today: dt.date) -> int:
    """How many of the two forms after its last one a group has missed: 0, 1 or 2.

    After two, the next one is the third in a row, and missing that costs the status.
    """
    days = [day_to_give(last_filed.plus(-12 * left), ends_in, dt.date.min) for left in (2, 1)]
    return sum(day < today for day in days)


def first_due_dates(since: Month, ends_in: int) -> list[dt.date]:
    """The first three due dates of a group that became tax-exempt, or got that status back.

    The tax year of that month counts as the first. Without any filing, the third date costs the
    status: 74% of 12,314 such groups lost it on that day in 2026. But 15% of those whose second
    date it was lost it, too, and 1.5% on their first. They must have existed for longer.
    """
    ends_in = ends_in or 12
    before = Month(since.year - (since.month <= ends_in), ends_in)
    return [filing_deadline(before.plus(12 * years)).due for years in (1, 2, 3)]


@cache
def could_lose_status(last_filed: Month, first: dt.date, until: dt.date) -> bool:
    """Whether that can happen between two days, whatever month its tax years end in now."""
    return any(first <= loss_deadline(last_filed, month).due <= until for month in range(1, 13))


def _next_business_day(day: dt.date) -> dt.date:
    while day.weekday() in (_SATURDAY, _SUNDAY) or day in _holidays(day.year):
        day += dt.timedelta(days=1)
    return day


def _holidays(year: int) -> tuple[dt.date, ...]:
    """The only legal holidays that can move a deadline starting on the 15th.

    Tax deadlines skip legal holidays in the District of Columbia (26 U.S.C. 7503), which
    adds Emancipation Day to the federal ones.
    """
    emancipation_day = dt.date(year, 4, 16)
    if emancipation_day.weekday() == _SATURDAY:
        emancipation_day -= dt.timedelta(days=1)
    elif emancipation_day.weekday() == _SUNDAY:
        emancipation_day += dt.timedelta(days=1)
    martin_luther_king_day = _third_monday(year, 1)
    presidents_day = _third_monday(year, 2)
    return martin_luther_king_day, presidents_day, emancipation_day


def _third_monday(year: int, month: int) -> dt.date:
    earliest = dt.date(year, month, 15)
    return earliest + dt.timedelta(days=-earliest.weekday() % 7)
