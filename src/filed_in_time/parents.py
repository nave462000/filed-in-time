"""Rank parent organizations by how many chapters they're likely to lose.

Chapters of a fraternity, a veterans' group or a union often share their parent's group
exemption, and so its group number. One email to a head office can reach all of them.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from filed_in_time import backtest, irs, risk, sources
from filed_in_time.deadlines import Month, could_lose_status, day_to_give, loss_deadline
from filed_in_time.irs import Group
from filed_in_time.report import BACKTEST_LAST_FILED
from filed_in_time.risk import AtRisk, Status

_NO_PARENT = "0000"
_FILES_GROUP_RETURNS = "03"
"""The filing code of the separate entity a parent sets up to file for its chapters."""


@dataclass
class Parent:
    """A parent organization and what the IRS files say about its chapters."""

    group_number: str
    name: str = ""
    at_risk: list[AtRisk] = field(default_factory=list)
    chapters: int = 0
    up_to_date: int = 0
    """Chapters with a return on file for a tax year that ended in the last full year."""
    was_at_risk: int = 0
    """Chapters that were heading for last year's deadline."""
    lost: int = 0
    """How many of those lost their status."""
    has_group_return_entity: bool = False
    last_group_return: Month | None = None
    office: AtRisk | None = None
    """The head office, if it's about to lose its own status. Its chapters would lose theirs too."""
    is_too_late: bool = False
    """Whether the head office's own deadline has passed. Then nobody can say how they all stand."""

    def expected_losses(self, typical_share: float) -> float:
        """Chapters at risk now, times the share lost last year.

        A parent with no chapters at risk last year gets the share for all chapters.
        """
        share = self.lost / self.was_at_risk if self.was_at_risk else typical_share
        return len(self.at_risk) * share

    def shared_city(self) -> tuple[str, int]:
        """The place most at-risk chapters are registered, and how many are.

        Many in one place usually means one person or office looks after them all.
        """
        places = Counter(f"{c.group.city.title()}, {c.group.state}" for c in self.at_risk)
        return places.most_common(1)[0]


@dataclass
class Ranking:
    parents: list[Parent]
    """Every parent with a chapter at risk, most expected losses first."""
    typical_share: float
    """The share of all at-risk chapters that lost their status last year."""
    as_of: dt.date
    """The date of the older of the two files the at-risk list comes from."""
    offices: list[Parent] = field(default_factory=list)
    """Every parent whose head office is at risk itself, the earliest deadline first."""

    def expected_losses(self, parents: list[Parent]) -> float:
        return sum(parent.expected_losses(self.typical_share) for parent in parents)


def rank(data_dir: Path, today: dt.date, until: dt.date, is_for_messages: bool = False) -> Ranking:
    """Find every chapter due to lapse between two days, and rank their parents.

    The totals go by the most likely day for each chapter. Messages go by the earliest possible one.
    """
    parents: defaultdict[str, Parent] = defaultdict(lambda: Parent(""))
    _count_last_year(parents, data_dir)

    epostcards = sources.latest(sources.EPOSTCARDS, data_dir)
    soon = {
        filing.ein: filing
        for filing in irs.read_filings(epostcards.path)
        if could_lose_status(filing.year_end, today, until)
    }
    active = [sources.latest(source, data_dir) for source in sources.ACTIVE_LIST]
    as_of = min(epostcards.published, *(file.published for file in active))

    def day(last_filed: Month, group: Group) -> dt.date:
        if is_for_messages:
            return day_to_give(last_filed, group.tax_year_ends_in, as_of)
        return loss_deadline(last_filed, group.tax_year_ends_in).due

    last_full_year = Month(today.year - 1, 1)
    offices: dict[str, Group] = {}
    for group in irs.read_groups(file.path for file in active):
        if group.group_number == _NO_PARENT:
            continue
        parent = parents[group.group_number]
        if group.is_parent:
            parent.name = group.name
            offices[group.ein] = group
        elif group.filing_code == _FILES_GROUP_RETURNS:
            parent.has_group_return_entity = True
            parent.last_group_return = group.last_return
        elif group.is_chapter:
            parent.chapters += 1
            parent.up_to_date += bool(group.last_return and group.last_return >= last_full_year)
            filing = soon.get(group.ein)
            if filing and risk.assess(filing, group) is Status.AT_RISK:
                due = day(filing.year_end, group)
                if today <= due <= until:
                    parent.at_risk.append(AtRisk(group, filing.year_end, due))

    for number, parent in parents.items():
        parent.group_number = number
        if not parent.name and parent.at_risk:  # A few parents aren't on the list themselves.
            parent.name = parent.at_risk[0].group.name
    typical_share = sum(p.lost for p in parents.values()) / max(
        1, sum(p.was_at_risk for p in parents.values())
    )
    ranked = sorted(
        (parent for parent in parents.values() if parent.at_risk),
        key=lambda parent: (-parent.expected_losses(typical_share), parent.group_number),
    )
    theirs = {f.ein: f for f in irs.read_filings(epostcards.path) if f.ein in offices}
    for ein, office in offices.items():
        status, last_filed = risk.assess_by_any_form(office, theirs.get(ein))
        if status is Status.AT_RISK and last_filed:
            parent, due = parents[office.group_number], day(last_filed, office)
            parent.is_too_late |= due < today
            if today <= due <= until and (not parent.office or due < parent.office.due):
                parent.office = AtRisk(office, last_filed, due)
    in_danger = sorted(
        (parent for parent in parents.values() if parent.office and parent.chapters),
        key=lambda parent: (parent.office and parent.office.due, -parent.chapters),
    )
    return Ranking(ranked, typical_share, as_of, in_danger)


def _count_last_year(parents: defaultdict[str, Parent], data_dir: Path) -> None:
    deadline = loss_deadline(BACKTEST_LAST_FILED).listed
    revocations = sources.latest(sources.REVOCATIONS, data_dir)
    lost = {row.ein for row in irs.read_revocations(revocations.path) if row.listed == deadline}
    archive = sources.latest(sources.ACTIVE_LIST_JANUARY_2026, data_dir)
    for group in irs.read_groups([archive.path]):
        if (
            group.is_chapter
            and group.group_number != _NO_PARENT
            and backtest.was_at_risk(group, BACKTEST_LAST_FILED)
        ):
            parents[group.group_number].was_at_risk += 1
            parents[group.group_number].lost += group.ein in lost


def to_text(ranking: Ranking, top: int) -> str:
    """The ranking with names, for the owner's eyes."""
    lines = ["Private: this names organizations. For totals only, add --totals.\n"]
    if ranking.offices:
        lines.append("About to lose their own status, and all their chapters' with it:\n")
        for parent in ranking.offices:
            due = parent.office and parent.office.due
            lines.append(
                f"{due}  {parent.group_number:6} {parent.name[:44]:44} {parent.chapters:5,}"
            )
        lines.append("\nWith chapters at risk:\n")
    lines.append(
        f"{'Group':6} {'Parent organization':44} {'At risk':>7} {'Lost last year':>15} "
        f"{'Expected':>9}  {'Up to date':>13}  First due"
    )
    for parent in ranking.parents[:top]:
        history = f"{parent.lost} of {parent.was_at_risk}" if parent.was_at_risk else "no history"
        lines.append(
            f"{parent.group_number:6} {parent.name[:44]:44} {len(parent.at_risk):7,} "
            f"{history:>15} {parent.expected_losses(ranking.typical_share):9.1f}  "
            f"{parent.up_to_date:5,} of {parent.chapters:5,}  {min(c.due for c in parent.at_risk)}"
            f"{'  Its head office is too late itself.' if parent.is_too_late else ''}"
        )
    return "\n".join(lines) + "\n"


def totals_to_markdown(ranking: Ranking, today: dt.date, until: dt.date, top: int) -> str:
    """The same ranking without names, so it can be published."""

    def row(label: str, parents: list[Parent]) -> str:
        at_risk = sum(len(parent.at_risk) for parent in parents)
        expected = ranking.expected_losses(parents)
        return f"| {label} | {len(parents):,} | {at_risk:,} | {expected:,.0f} |"

    everyone = ranking.parents
    first = ranking.parents[:top]
    share = ranking.expected_losses(first) / (ranking.expected_losses(everyone) or 1)
    offices, theirs = len(ranking.offices), sum(parent.chapters for parent in ranking.offices)
    return "\n".join(
        [
            f"# Parent organizations with chapters due from {today} to {until}",
            "",
            f"No organization is named here, on purpose. From IRS files as of {ranking.as_of}.",
            "",
            "| | Parents | Chapters at risk | Expected losses |",
            "| --- | ---: | ---: | ---: |",
            row(f"Top {len(first)}", first),
            row("All", everyone),
            "",
            f"The top {len(first)} account for {share:.0%} of the expected losses.",
            "",
            "Expected losses are the chapters at risk now, times the share of that parent's "
            f"at-risk chapters that lost their status last year. Across all parents that share was "
            f"{ranking.typical_share:.0%}, which stands in for parents that had none at risk then.",
            "",
            f"Head offices that are about to lose their own status: {offices:,}. Their {theirs:,} "
            "chapters would lose theirs too, even those that have filed.",
            "",
        ]
    )
