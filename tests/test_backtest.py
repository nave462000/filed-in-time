import pytest

from filed_in_time import backtest
from filed_in_time.backtest import Outcome
from filed_in_time.deadlines import Month
from filed_in_time.irs import Filing, Group

LAST_FILED = Month(2022, 12)
SAME = Group("000000001", "CA", "0000", "3", "02", LAST_FILED, 2010)
LONGER_FORM = SAME._replace(last_return=Month(2024, 12))
OLD_EPOSTCARD = Filing("000000001", 2022, LAST_FILED, terminated=False)
NEW_EPOSTCARD = Filing("000000001", 2025, Month(2025, 12), terminated=False)


@pytest.mark.parametrize(
    ("lost", "now", "filing", "expected"),
    [
        (True, None, OLD_EPOSTCARD, Outcome.LOST),
        (True, SAME, NEW_EPOSTCARD, Outcome.LOST),
        (False, SAME, NEW_EPOSTCARD, Outcome.FILED),
        (False, LONGER_FORM, OLD_EPOSTCARD, Outcome.FILED),
        (False, None, NEW_EPOSTCARD, Outcome.FILED),
        (False, None, OLD_EPOSTCARD, Outcome.LEFT),
        (False, None, None, Outcome.LEFT),
        (False, SAME, OLD_EPOSTCARD, Outcome.UNCHANGED),
        (False, SAME._replace(last_return=None), None, Outcome.UNCHANGED),
    ],
)
def test_outcomes(lost: bool, now: Group | None, filing: Filing | None, expected: Outcome) -> None:
    assert backtest.outcome(LAST_FILED, lost, now, filing) is expected


def test_the_cohort_is_small_groups_that_last_filed_for_one_year() -> None:
    assert backtest.was_at_risk(SAME, LAST_FILED)
    assert not backtest.was_at_risk(SAME._replace(filing_code="01"), LAST_FILED)
    assert not backtest.was_at_risk(LONGER_FORM, LAST_FILED)
    assert not backtest.was_at_risk(SAME._replace(last_return=None), LAST_FILED)
