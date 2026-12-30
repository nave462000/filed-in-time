"""Count the groups at risk, and what became of last year's.

The report holds totals only. A public list of groups about to lapse would mostly help scammers.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from filed_in_time import backtest, irs, risk, screening, sources
from filed_in_time.backtest import Outcome
from filed_in_time.deadlines import Month, could_lose_status, loss_deadline
from filed_in_time.irs import Filing, Group, RowCount
from filed_in_time.risk import Status
from filed_in_time.screening import Reason

BACKTEST_LAST_FILED = Month(2022, 12)
"""Groups that last filed for 2022 were heading for the May 15, 2026 deadline."""

RECOVERY_YEAR = 2023
"""Losses from this year have had time to be reversed."""


class File(NamedTuple):
    label: str
    published: dt.date
    rows: RowCount


@dataclass
class NeverFiled:
    """Small groups that have never filed anything, so the e-Postcard file can't show them.

    Counted by the year the IRS recognized them. A group's first form covers that year, so one
    recognized in 2023 that never filed was due to lose its status in May 2026.
    """

    then: int = 0
    then_lost: int = 0
    now: int = 0
    now_in_state: int = 0


@dataclass
class Report:
    today: dt.date
    state: str
    files: list[File] = field(default_factory=list)
    statuses: Counter[Status] = field(default_factory=Counter)
    at_risk: Counter[dt.date] = field(default_factory=Counter)
    at_risk_in_state: Counter[dt.date] = field(default_factory=Counter)
    left_out: Counter[Reason] = field(default_factory=Counter)
    left_out_in_state: Counter[Reason] = field(default_factory=Counter)
    outcomes: defaultdict[str, Counter[Outcome]] = field(
        default_factory=lambda: defaultdict(Counter)
    )
    stand_in: int = 0
    stand_in_matches: int = 0
    losses: int = 0
    small_losses: int = 0
    small_losses_never_filed: int = 0
    never_filed: NeverFiled = field(default_factory=NeverFiled)
    lapsed_filers: int = 0
    lapsed_filers_reinstated: int = 0


def build(data_dir: Path, today: dt.date, state: str = "CA") -> Report:
    """Read every file once and count.

    Each pass keeps only the groups a later pass needs, so this runs in a few hundred megabytes.
    """
    report = Report(today, state)

    lost: set[str] = set()
    lapsed: dict[str, bool] = {}
    deadline = loss_deadline(BACKTEST_LAST_FILED).listed
    paths, rows = _open(report, "Automatic revocations", [sources.REVOCATIONS], data_dir)
    for revocation in irs.read_revocations(paths[0], rows):
        if revocation.listed == deadline:
            lost.add(revocation.ein)
        if revocation.listed.year == RECOVERY_YEAR:
            lapsed[revocation.ein] = revocation.reinstated is not None
    report.losses = len(lost)

    cohort: dict[str, Group] = {}
    archive = [sources.ACTIVE_LIST_JANUARY_2026]
    paths, rows = _open(report, "Active list, archived copy", archive, data_dir)
    for group in irs.read_groups(paths, rows):
        if backtest.was_at_risk(group, BACKTEST_LAST_FILED):
            cohort[group.ein] = group
        if group.is_small:
            _count_blind_spot(report, group, group.ein in lost)

    soon: dict[str, Filing] = {}
    cohort_filings: dict[str, Filing] = {}
    has_filed: set[str] = set()
    paths, rows = _open(report, "e-Postcards", [sources.EPOSTCARDS], data_dir)
    for filing in irs.read_filings(paths[0], rows):
        has_filed.add(filing.ein)
        if could_lose_status(filing.year_end, today, today + risk.HORIZON):
            soon[filing.ein] = filing
        if filing.ein in cohort:
            cohort_filings[filing.ein] = filing
        if filing.ein in lapsed:
            report.lapsed_filers += 1
            report.lapsed_filers_reinstated += lapsed[filing.ein]

    active: dict[str, Group] = {}
    stand_in: set[str] = set()
    paths, rows = _open(report, "Active list", sources.ACTIVE_LIST, data_dir)
    for group in irs.read_groups(paths, rows):
        if group.ein in soon or group.ein in cohort:
            active[group.ein] = group
        if backtest.was_at_risk(group, BACKTEST_LAST_FILED.plus(12)):
            stand_in.add(group.ein)
        if _never_filed(group, BACKTEST_LAST_FILED.year + 2) and group.ein not in has_filed:
            report.never_filed.now += 1
            report.never_filed.now_in_state += group.state == state

    report.stand_in = len(stand_in)
    upcoming = loss_deadline(BACKTEST_LAST_FILED.plus(12)).due
    screen = screening.load(data_dir)
    for ein, filing in soon.items():
        now = active.get(ein)
        due = risk.loss_date(filing, now) if now else loss_deadline(filing.year_end).due
        if not risk.is_soon(due, today):
            continue
        status = risk.assess(filing, now)
        report.statuses[status] += 1
        if status is Status.AT_RISK and now is not None:
            report.at_risk[due] += 1
            report.at_risk_in_state[due] += now.state == state
            report.stand_in_matches += ein in stand_in and due == upcoming
            if reason := screen.reason(ein, now.name, now.city, now.state):
                report.left_out[reason] += 1
                report.left_out_in_state[reason] += now.state == state

    for ein, then in cohort.items():
        result = backtest.outcome(
            BACKTEST_LAST_FILED, ein in lost, active.get(ein), cohort_filings.get(ein)
        )
        report.outcomes[_kind(then)][result] += 1
    return report


def _open(
    report: Report, label: str, wanted: Sequence[sources.Source], data_dir: Path
) -> tuple[list[Path], RowCount]:
    cached = [sources.latest(source, data_dir) for source in wanted]
    rows = RowCount()
    report.files.append(File(label, min(file.published for file in cached), rows))
    return [file.path for file in cached], rows


def _count_blind_spot(report: Report, group: Group, lost: bool) -> None:
    if lost:
        report.small_losses += 1
        report.small_losses_never_filed += group.last_return is None
    if _never_filed(group, BACKTEST_LAST_FILED.year + 1):
        report.never_filed.then += 1
        report.never_filed.then_lost += lost


def _never_filed(group: Group, recognized: int) -> bool:
    if group.recognized is None or group.recognized.year != recognized:
        return False
    return group.is_small and group.last_return is None


def _kind(group: Group) -> str:
    if group.is_chapter:
        return "Chapters of a parent organization"
    if group.affiliation == "3":
        return "Independent groups"
    return "Parents and others"


def to_markdown(report: Report) -> str:
    """Lay the report out as Markdown, which also reads well in a terminal."""
    sections = [
        f"# Totals for {_long(report.today)}",
        "No group is named here, on purpose.",
        _files(report),
        "## Groups about to lose their status",
        *_at_risk(report),
        "## Groups that hear nothing from us",
        *_left_out(report),
        "## Back-test",
        *_backtest(report),
        "## What the rule can't see",
        *_blind_spot(report),
        "## After the loss",
        f"{_n(report.lapsed_filers)} groups that had filed e-Postcards lost their status in "
        f"{RECOVERY_YEAR}. {_part(report.lapsed_filers_reinstated, report.lapsed_filers)} "
        "have had it restored.",
    ]
    return "\n\n".join(sections) + "\n"


def _files(report: Report) -> str:
    return _table(
        ("File", "Published", "Rows read", "Rows skipped"),
        (
            (file.label, str(file.published), _n(file.rows.read), _n(file.rows.unreadable))
            for file in sorted(report.files)
        ),
    )


def _at_risk(report: Report) -> list[str]:
    return [
        f"{_n(report.statuses.total())} groups last filed an e-Postcard long enough ago that "
        "their third missed deadline falls in the next 12 months.",
        _table(
            ("Where they stand", "Groups"),
            ((_capitalized(status), _n(n)) for status, n in report.statuses.most_common()),
        ),
        "Those at risk, by deadline:",
        _table(
            ("Deadline", "At risk", f"In {report.state}"),
            [
                *(
                    (str(due), _n(n), _n(report.at_risk_in_state[due]))
                    for due, n in sorted(report.at_risk.items())
                ),
                ("All", _n(report.at_risk.total()), _n(report.at_risk_in_state.total())),
            ],
        ),
    ]


def _left_out(report: Report) -> list[str]:
    everyone, left_out = report.at_risk.total(), report.left_out.total()
    return [
        f"{_part(left_out, everyone)} of the groups at risk are on a list of who to leave out. In "
        "California, missed paperwork alone can lead to that.",
        _table(
            ("Why", "Groups", f"In {report.state}"),
            [
                *(
                    (_capitalized(reason), _n(n), _n(report.left_out_in_state[reason]))
                    for reason, n in report.left_out.most_common()
                ),
                ("All", _n(left_out), _n(report.left_out_in_state.total())),
            ],
        ),
    ]


def _backtest(report: Report) -> list[str]:
    outcomes: Counter[Outcome] = sum(report.outcomes.values(), Counter())
    everyone = outcomes.total()
    kinds = sorted(report.outcomes.items(), key=lambda item: -item[1].total())
    upcoming = loss_deadline(BACKTEST_LAST_FILED.plus(12)).due
    return [
        f"{_n(everyone)} small groups on the archived list were heading for the "
        f"{_long(loss_deadline(BACKTEST_LAST_FILED).due)} deadline. What today's files say "
        "about them:",
        _table(
            ("Outcome", "Groups", "Share"),
            (
                (_capitalized(what), _n(n), _share(n, everyone))
                for what, n in outcomes.most_common()
            ),
        ),
        _table(
            ("Kind", "Groups", "Lost their status", "Filed on their own"),
            (
                (
                    kind,
                    _n(counts.total()),
                    _share(counts[Outcome.LOST], counts.total()),
                    _share(counts[Outcome.FILED], counts.total()),
                )
                for kind, counts in kinds
            ),
        ),
        "The archived list doesn't show e-Postcards, so the back-test picks its groups from the "
        f"list alone. Doing the same with today's list picks {_n(report.stand_in)} groups for "
        f"{_long(upcoming)}, including {_part(report.stand_in_matches, report.at_risk[upcoming])} "
        f"of the {_n(report.at_risk[upcoming])} the full rule finds.",
    ]


def _blind_spot(report: Report) -> list[str]:
    flagged = sum(counts[Outcome.LOST] for counts in report.outcomes.values())
    never = report.never_filed
    next_deadline = loss_deadline(BACKTEST_LAST_FILED.plus(12)).due
    return [
        f"{_n(report.losses)} groups of every size lost their status that day. "
        f"{_n(report.small_losses)} of them were small groups on the archived list. "
        f"The rule flagged {_part(flagged, report.small_losses)} of those. "
        f"Another {_part(report.small_losses_never_filed, report.small_losses)} had never filed "
        "anything, so the e-Postcard file doesn't show them.",
        _table(
            ("Small groups that have never filed", "Groups", "Lost their status"),
            [
                (
                    f"Recognized in {BACKTEST_LAST_FILED.year + 1}, on the archived list",
                    _n(never.then),
                    _part(never.then_lost, never.then),
                ),
                (
                    f"Recognized in {BACKTEST_LAST_FILED.year + 2}, on today's list",
                    f"{_n(never.now)} ({_n(never.now_in_state)} in {report.state})",
                    f"Due {next_deadline}",
                ),
            ],
        ),
    ]


def _table(header: Sequence[str], rows: Iterable[Sequence[str]]) -> str:
    lines = [header, ["---"] + ["---:"] * (len(header) - 1), *rows]
    return "\n".join(f"| {' | '.join(line)} |" for line in lines)


def _n(number: int) -> str:
    return f"{number:,}"


def _share(part: int, whole: int) -> str:
    """The share in percent. It's never 100% if anyone is missing."""
    if not whole:
        return "n/a"
    return "100%" if part == whole else f"{min(part / whole, 0.99):.0%}"


def _part(part: int, whole: int) -> str:
    return f"{_n(part)} ({_share(part, whole)})"


def _long(day: dt.date) -> str:
    return f"{day:%B} {day.day}, {day.year}"


def _capitalized(text: str) -> str:
    return text[0].upper() + text[1:]
