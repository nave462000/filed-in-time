"""Decide which groups are about to lose their tax-exempt status for not filing."""

from __future__ import annotations

import datetime as dt
from enum import StrEnum
from typing import NamedTuple

from filed_in_time import deadlines
from filed_in_time.deadlines import Month, loss_deadline
from filed_in_time.irs import Filing, Group

HORIZON = dt.timedelta(days=365)

_MUST_FILE_YEARLY = ("01", "02")
"""IRS filing codes for Form 990 or 990-EZ (01) and Form 990-N (02).

Other codes cover churches, government bodies and chapters on a parent's group return.
"""


class Status(StrEnum):
    """Where a group stands, given its last e-Postcard and its entry on the active list."""

    AT_RISK = "at risk"
    NOT_ACTIVE = "no longer on the active list"
    NO_YEARLY_FORM = "not required to file every year"
    CLOSED = "told the IRS it has closed"
    FILED_SINCE = "filed a longer form since"
    MISSING = "not in the e-Postcard file"


class AtRisk(NamedTuple):
    """A group on course to lose its status, and when."""

    group: Group
    last_filed: Month
    due: dt.date


def assess(filing: Filing, group: Group | None) -> Status:
    """Apply every test except the deadline itself."""
    if group is None:
        return Status.NOT_ACTIVE
    if group.filing_code not in _MUST_FILE_YEARLY:
        return Status.NO_YEARLY_FORM
    if filing.terminated:
        return Status.CLOSED
    if group.last_return is not None and group.last_return > filing.year_end:
        return Status.FILED_SINCE
    return Status.AT_RISK


def assess_by_any_form(group: Group, epostcard: Filing | None) -> tuple[Status, Month | None]:
    """The same for a group that may file a longer form, and its last filing of any kind.

    Most head offices do, and many have never sent an e-Postcard. So this starts from the active
    list.
    """
    last_filed = group.last_return
    if epostcard and (last_filed is None or epostcard.year_end >= last_filed):
        if epostcard.terminated:
            return Status.CLOSED, epostcard.year_end
        last_filed = epostcard.year_end
    if group.filing_code not in _MUST_FILE_YEARLY:
        return Status.NO_YEARLY_FORM, last_filed
    return (Status.AT_RISK if last_filed else Status.MISSING), last_filed


def loss_date(filing: Filing, group: Group) -> dt.date:
    """When the group loses its status if it files nothing more."""
    return loss_deadline(filing.year_end, group.tax_year_ends_in).due


def day_to_give(filing: Filing, group: Group, as_of: dt.date) -> dt.date:
    """The day to name in a message to or about the group. It's never later than `loss_date`."""
    return deadlines.day_to_give(filing.year_end, group.tax_year_ends_in, as_of)


def is_soon(due: dt.date, today: dt.date) -> bool:
    """Whether a deadline falls in the next 12 months."""
    return today <= due <= today + HORIZON
