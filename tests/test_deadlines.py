import datetime as dt
from itertools import product

import pytest

from filed_in_time.deadlines import (
    Month,
    could_lose_status,
    day_to_give,
    filing_deadline,
    loss_deadline,
)


@pytest.mark.parametrize(
    ("last_filed", "listed", "due", "why"),
    [
        (Month(2023, 12), "2027-05-15", "2027-05-17", "the 15th is a Saturday"),
        (Month(2022, 12), "2026-05-15", "2026-05-15", "a Friday, so it doesn't move"),
        (Month(2023, 9), "2027-02-15", "2027-02-16", "Presidents' Day"),
        (Month(2020, 8), "2024-01-15", "2024-01-16", "Martin Luther King Jr. Day"),
        (Month(2018, 11), "2022-04-15", "2022-04-18", "Emancipation Day, observed on a Friday"),
        (Month(2024, 11), "2028-04-15", "2028-04-18", "a weekend, then Emancipation Day"),
        (Month(2024, 6), "2027-11-15", "2027-11-15", "a June year end, so due in November"),
    ],
)
def test_a_group_loses_its_status_on_the_third_missed_deadline(
    last_filed: Month, listed: str, due: str, why: str
) -> None:
    deadline = loss_deadline(last_filed)
    assert deadline.listed == dt.date.fromisoformat(listed)
    assert deadline.due == dt.date.fromisoformat(due), why


@pytest.mark.parametrize(
    ("last_filed", "ends_in", "due", "why"),
    [
        (Month(2024, 10), 12, "2027-05-17", "began in 2023, so 2026 is the third one missed"),
        (Month(2024, 6), 12, "2027-05-17", "began in 2023 too"),
        (Month(2024, 1), 12, "2027-05-17", "and so did this one"),
        (Month(2023, 12), 6, "2027-11-15", "the one that begins in July 2026 is the third"),
        (Month(2023, 12), 11, "2028-04-18", "it begins in December 2026"),
        (Month(2023, 12), 12, "2027-05-17", "nothing changed"),
        (Month(2024, 6), 6, "2027-11-15", "nothing changed here either"),
        (Month(2024, 6), 0, "2027-11-15", "nobody knows of a change"),
    ],
)
def test_a_changed_tax_year_is_counted_by_the_year_it_begins_in(
    last_filed: Month, ends_in: int, due: str, why: str
) -> None:
    assert loss_deadline(last_filed, ends_in).due == dt.date.fromisoformat(due), why


def test_counts_right_whatever_month_a_tax_year_ended_in_and_ends_in_now() -> None:
    """The third one missed begins three calendar years after the last one filed for."""
    for old, now in product(range(1, 13), repeat=2):
        last = Month(2024, old)
        ends = [Month(year, now) for year in range(2025, 2030)]
        (third,) = [end for end in ends if end.plus(-11).year == last.plus(-11).year + 3]
        assert loss_deadline(last, now) == filing_deadline(third)
        due = filing_deadline(third).due
        assert could_lose_status(last, due, due), "it mustn't be sorted out beforehand"
        if now == old:
            assert third == last.plus(36)
    assert not could_lose_status(Month(2024, 12), dt.date(2030, 1, 1), dt.date(2030, 12, 31))


def test_a_message_never_gives_a_later_day_than_the_rule() -> None:
    """It gives an earlier one if that's the month its tax year ended in, and still possible."""
    a_day = dt.timedelta(days=1)
    for old, now in product(range(1, 13), repeat=2):
        last = Month(2024, old)
        rule, other = loss_deadline(last, now).due, loss_deadline(last).due
        for as_of in (dt.date(2026, 12, 7), other):
            assert day_to_give(last, now, as_of) == min(rule, other)
        for as_of in (other + a_day, rule, rule + a_day, rule + 400 * a_day):
            assert day_to_give(last, now, as_of) == (rule if as_of > other else min(rule, other))
    assert day_to_give(Month(2023, 12), 0, dt.date(2026, 12, 7)) == dt.date(2027, 5, 17)


def test_the_irs_example_of_an_adjusted_date() -> None:
    """https://www.irs.gov/charities-non-profits/automatic-revocation-of-exemption-list-notice-regarding-effective-date-of-revocation"""
    deadline = filing_deadline(Month(2009, 12))
    assert deadline == (dt.date(2010, 5, 15), dt.date(2010, 5, 17))


def test_months_carry_over_years_and_sort_by_date() -> None:
    assert Month(2023, 12).plus(5) == Month(2024, 5)
    assert Month(2023, 1).plus(-1) == Month(2022, 12)
    assert Month(2023, 12) < Month(2024, 1)
    assert str(Month(2024, 3)) == "2024-03"
