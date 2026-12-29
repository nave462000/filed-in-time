import datetime as dt

import pytest
from made_up import group as make_group

from filed_in_time import risk
from filed_in_time.deadlines import Month
from filed_in_time.irs import Filing, Group
from filed_in_time.risk import Status

LAST_FILING = Filing("000000001", 2023, Month(2023, 12), terminated=False)
ACTIVE = make_group(last_return=Month(2023, 12))


@pytest.mark.parametrize(
    ("group", "status"),
    [
        (ACTIVE, Status.AT_RISK),
        (ACTIVE._replace(filing_code="01"), Status.AT_RISK),
        (ACTIVE._replace(last_return=None), Status.AT_RISK),
        (ACTIVE._replace(last_return=Month(2022, 12)), Status.AT_RISK),
        (ACTIVE._replace(last_return=Month(2024, 1)), Status.FILED_SINCE),
        (ACTIVE._replace(filing_code="06"), Status.NO_YEARLY_FORM),
        (ACTIVE._replace(filing_code="03"), Status.NO_YEARLY_FORM),
        (None, Status.NOT_ACTIVE),
    ],
)
def test_a_group_is_at_risk_only_if_every_test_holds(group: Group | None, status: Status) -> None:
    assert risk.assess(LAST_FILING, group) is status


def test_a_group_that_said_it_closed_is_not_at_risk() -> None:
    assert risk.assess(LAST_FILING._replace(terminated=True), ACTIVE) is Status.CLOSED


@pytest.mark.parametrize(
    ("due", "soon"),
    [("2026-12-28", False), ("2026-12-29", True), ("2027-05-17", True), ("2028-01-18", False)],
)
def test_looks_12_months_ahead(due: str, soon: bool) -> None:
    assert risk.is_soon(dt.date.fromisoformat(due), today=dt.date(2026, 12, 29)) is soon
