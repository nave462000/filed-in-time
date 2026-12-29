"""Check the rule against what happened to last year's groups.

The live rule reads the e-Postcard file, but the IRS publishes only the current one. What does
survive is the active list, archived monthly by the Urban Institute's National Center for
Charitable Statistics. So the back-test picks last year's groups from the archived list alone:
small filers whose latest return was for the tax year three years before the deadline.
"""

from __future__ import annotations

from enum import StrEnum

from filed_in_time.deadlines import Month
from filed_in_time.irs import Filing, Group


class Outcome(StrEnum):
    """What became of a group that was heading for a deadline."""

    LOST = "lost its status on the deadline"
    FILED = "filed something later"
    LEFT = "left the active list"
    UNCHANGED = "no change"


def was_at_risk(group: Group, last_filed: Month) -> bool:
    """Whether the archived list alone shows a small group last filing for this tax year."""
    return group.is_small and group.last_return == last_filed


def outcome(last_filed: Month, lost: bool, now: Group | None, filing: Filing | None) -> Outcome:
    """Compare where a group stood then with what today's files say about it.

    Losing status comes first. A few groups both lost it and show a later filing, and filing
    after the deadline doesn't undo the loss.
    """
    if lost:
        return Outcome.LOST
    if now is not None and now.last_return is not None and now.last_return > last_filed:
        return Outcome.FILED
    if filing is not None and filing.year_end > last_filed:
        return Outcome.FILED
    if now is None:
        return Outcome.LEFT
    return Outcome.UNCHANGED
