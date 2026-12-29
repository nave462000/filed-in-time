import datetime as dt

import pytest

from filed_in_time.deadlines import Month, filing_deadline, loss_deadline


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


def test_the_irs_example_of_an_adjusted_date() -> None:
    """https://www.irs.gov/charities-non-profits/automatic-revocation-of-exemption-list-notice-regarding-effective-date-of-revocation"""
    deadline = filing_deadline(Month(2009, 12))
    assert deadline == (dt.date(2010, 5, 15), dt.date(2010, 5, 17))


def test_months_carry_over_years_and_sort_by_date() -> None:
    assert Month(2023, 12).plus(5) == Month(2024, 5)
    assert Month(2023, 1).plus(-1) == Month(2022, 12)
    assert Month(2023, 12) < Month(2024, 1)
    assert str(Month(2024, 3)) == "2024-03"
