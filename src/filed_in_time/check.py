"""Say how someone's own groups stand, for anyone who looks after one or more of them.

All it needs is their tax IDs and the IRS's public files. It saves nothing and sends nothing.
"""

from __future__ import annotations

import datetime as dt
import re
import sys
from collections.abc import Iterable
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple

from filed_in_time import irs, messages, risk, sources
from filed_in_time.answers import TEXTS
from filed_in_time.deadlines import Month, day_to_give, first_due_dates, forms_missed
from filed_in_time.irs import Filing, Group
from filed_in_time.messages import long_date
from filed_in_time.risk import Status

FILES = (sources.EPOSTCARDS, sources.REVOCATIONS, *sources.ACTIVE_LIST)
UNTIL_LISTED = dt.timedelta(days=120)
"""The IRS has listed nine in ten losses of status by then."""


class CheckError(Exception):
    """There's no tax ID in what was given."""


class Stands(StrEnum):
    """How a group stands, the most urgent first. The answer has these above the groups."""

    AT_RISK = "AT RISK. Without a filing by the day shown, the tax-exempt status is lost"
    UNCLEAR = (
        "UNCLEAR. The files can't say whether the status is still there. Please look it up first, "
        "or ask the IRS at 877-829-5500"
    )
    LOST = "STATUS LOST"
    NOT_ACTIVE = (
        "NOT ON THE LIST OF ACTIVE NONPROFITS. If the number is right, the group may have closed. "
        "A chapter may also have lost its status with its head office, or been taken off its "
        "list. Ask the head office, or the IRS at 877-829-5500"
    )
    NEW = (
        "NOTHING ON FILE YET since the group became tax-exempt, or got that status back. The next "
        "form is due by the day shown. If the group had existed for some years before, it can lose "
        "its status on that day"
    )
    BEHIND = (
        "NOT AT RISK YET, but the files don't show the newest form. If it wasn't filed, filing "
        "now keeps the status safe"
    )
    FINE = "NOT AT RISK"
    NO_FORM = (
        "NO YEARLY FORM 990-N, 990-EZ OR 990, says the IRS's list. That's usual for churches, and "
        "for chapters that their head office files for. But a private foundation needs Form "
        "990-PF, and loses its status after three missed ones as well. This doesn't check that"
    )
    CLOSED = "CLOSED"


class Result(NamedTuple):
    ein: str
    stands: Stands
    says: str = ""
    """What the files show, for the line about this group."""
    group: Group | None = None
    day: dt.date | None = None
    """The last day to file, or the day the status was lost."""
    longer_form: bool = False


class Answer(NamedTuple):
    results: list[Result]
    offices: list[Result]
    """The head offices of any chapters among them, and any that are among them."""
    published: tuple[dt.date, dt.date]
    """The dates of the oldest and the newest file."""


_TAX_ID = re.compile(
    r"(?<![\d.])(?<!\d-)(?:\d{2}[-\u2010-\u2015\u2212\u00a0 ]?\d{7}|\d{8})(?!\.?\d)"
)
"""With any dash or space in it. With eight digits, a spreadsheet has dropped the zero in front."""


def tax_ids(given: Iterable[str]) -> tuple[list[str], list[str]]:
    """Every tax ID that was typed, or that's in a file named there.

    And every line of a file that has a number in it, but no tax ID. It may have a typing error.
    """
    found: dict[str, None] = {}
    unread = []
    for item in given:
        lines = [item]
        if not re.fullmatch(r"[\d\W]+", item):
            try:
                lines = Path(item).read_text("utf-8", errors="replace").splitlines()
            except OSError as error:
                raise CheckError(f"{item} isn't a tax ID like 00-1234567, or a file") from error
        if any("\0" in line for line in lines):  # As in a spreadsheet. Text has no zero bytes.
            raise CheckError(f"{item} isn't a text file. If it's a spreadsheet, save it as CSV")
        eins = [_TAX_ID.findall(line) for line in lines]
        if not any(eins):
            raise CheckError(f"there's no tax ID like 00-1234567 in {item}")
        found |= dict.fromkeys(re.sub(r"\D", "", ein).zfill(9) for line in eins for ein in line)
        unread += [
            f"line {number} of {item}"
            for number, line in enumerate(lines, 1)
            if not eins[number - 1] and re.search(r"\d", line)
        ]
    return list(found), unread


def download(data_dir: Path) -> None:
    """Ask the IRS for newer files, once a day at most. The old ones are better than none."""
    yesterday = dt.datetime.now(dt.UTC) - dt.timedelta(days=1)
    for source in FILES:
        try:
            if sources.latest(source, data_dir).checked > yesterday:
                continue
        except sources.MissingFileError:
            print(f"Downloading a public file from the IRS: {source.name}", file=sys.stderr)
        try:
            sources.fetch(source, data_dir)
        except sources.DownloadError as error:
            print(f"Couldn't look for newer files. {error}", file=sys.stderr)
            return


def look_up(eins: Iterable[str], data_dir: Path, today: dt.date) -> Answer:
    files = [sources.latest(source, data_dir) for source in FILES]
    epostcards, revocations, *active = files
    wanted = dict.fromkeys(eins)
    groups = {
        group.ein: group
        for group in irs.read_groups(file.path for file in active)
        if group.ein in wanted or group.is_parent
    }
    theirs = [group for ein in wanted if (group := groups.get(ein))]
    numbers = {group.group_number for group in theirs if group.is_chapter or group.is_parent}
    offices = [
        group.ein for group in groups.values() if group.is_parent and group.group_number in numbers
    ]
    everyone = {*wanted, *offices}
    filings = {f.ein: f for f in irs.read_filings(epostcards.path) if f.ein in everyone}
    lost: dict[str, dt.date] = {}
    back: dict[str, dt.date] = {}
    for loss in irs.read_revocations(revocations.path):
        if loss.ein in everyone:
            latest, day = (back, loss.reinstated) if loss.reinstated else (lost, loss.listed)
            latest[loss.ein] = max(day, latest.get(loss.ein, day))

    def judge(ein: str) -> Result:
        return _judge(ein, groups.get(ein), filings.get(ein), lost.get(ein), back.get(ein), today)

    published = [file.published for file in files]
    return Answer(
        [judge(ein) for ein in wanted],
        [judge(ein) for ein in offices],
        (min(published), max(published)),
    )


def _judge(
    ein: str,
    group: Group | None,
    epostcard: Filing | None,
    lost_on: dt.date | None,
    back_on: dt.date | None,
    today: dt.date,
) -> Result:
    if group is None and lost_on:
        return Result(ein, Stands.LOST, f"lost on {long_date(lost_on)}", day=lost_on)
    if group is None:
        says = f"last filed for {messages.year(epostcard.year_end)}" if epostcard else ""
        return Result(ein, Stands.NOT_ACTIVE, says)

    status, last_filed = risk.assess_by_any_form(group, epostcard)
    # A group that's on both lists has its status back if it was recognized again, or has filed for
    # a later year. If not, nobody can say.
    since = _latest(group.recognized, _month(back_on))
    news, lost_in = _latest(since, last_filed), _month(lost_on)
    if lost_on and lost_in and not (news and news >= lost_in):
        says = f"on the list of lost statuses for {long_date(lost_on)}, but still on the active one"
        return Result(ein, Stands.UNCLEAR, says, group, lost_on)
    if status is Status.CLOSED:
        return Result(ein, Stands.CLOSED, "its last e-Postcard says that it has closed", group)
    if status is Status.NO_YEARLY_FORM:
        return Result(ein, Stands.NO_FORM, "", group)

    ends_in = group.tax_year_ends_in
    missed = forms_missed(last_filed, ends_in, today) if last_filed else 0
    # Once the status is back, the three years start again.
    is_back = missed and (lost_on or back_on) and last_filed and since and last_filed < since
    if last_filed is None or is_back:
        return _judge_without_a_filing(ein, group, since, today)

    longer_form = not epostcard or last_filed > epostcard.year_end
    filed = f"last filed for {messages.year(last_filed)}"
    if longer_form:
        filed += ", on a longer form"
    due = day_to_give(last_filed, ends_in, today)
    if due < today:
        return Result(
            ein, Stands.UNCLEAR, f"the last day to file was {long_date(due)}, {filed}", group, due
        )
    if missed == 0:
        return Result(ein, Stands.FINE, filed, group, due)
    if missed == 1:
        says = f"{filed}. Without a newer filing, the status is lost on {long_date(due)}"
        return Result(ein, Stands.BEHIND, says, group, due)
    says = f"file by {long_date(due)}, {filed}"
    return Result(ein, Stands.AT_RISK, says, group, due, longer_form)


def _judge_without_a_filing(ein: str, group: Group, since: Month | None, today: dt.date) -> Result:
    if since is None:
        return Result(ein, Stands.UNCLEAR, "nothing on file", group)
    says = f"tax-exempt since {since.year}"
    days = first_due_dates(since, group.tax_year_ends_in)
    ahead = [day for day in days if day >= today]
    if not ahead:
        return Result(ein, Stands.UNCLEAR, f"{says}, but nothing on file", group)
    says = f"file by {long_date(ahead[0])}, {says} and nothing filed since"
    longer_form = group.filing_code == "01"
    if longer_form:
        says += ". The IRS expects a longer form"
    if len(ahead) > 1:
        return Result(ein, Stands.NEW, says, group, ahead[0], longer_form)
    if today - days[1] <= UNTIL_LISTED:
        says += f". It may have lost its status on {long_date(days[1])}, so look it up first"
    return Result(ein, Stands.AT_RISK, says, group, ahead[0], longer_form)


def _month(day: dt.date | None) -> Month | None:
    return Month(day.year, day.month) if day else None


def _latest(*months: Month | None) -> Month | None:
    return max((month for month in months if month), default=None)


def to_text(answer: Answer, unread: list[str], today: dt.date) -> str:
    """The answer, with what to do. What it says about filing comes from the reviewed texts."""
    results = answer.results
    oldest, newest = map(long_date, answer.published)
    parts = [
        f"{len(results)} tax ID{'s' if len(results) > 1 else ''}, checked against public IRS files "
        f"published {f'between {oldest} and' if oldest != newest else 'on'} {newest}. The newest "
        "filings may be missing."
    ]
    if unread:
        more = f" and {len(unread) - 10} more" if len(unread) > 10 else ""
        parts.append(
            "NOT CHECKED. These have a number in them, but no tax ID like 00-1234567: "
            f"{', '.join(unread[:10])}{more}."
        )

    in_danger = (Stands.AT_RISK, Stands.UNCLEAR, Stands.CLOSED)
    if offices := [office for office in answer.offices if office.stands in in_danger]:
        parts.append(
            "FIRST OF ALL, THE HEAD OFFICE. If it loses its status, all of its chapters lose "
            f"theirs with it, even those that are up to date: {messages.CHAPTERS_LOSE_IT_TOO}\n"
            f"The same can happen if it closes.\n{_lines(offices)}"
        )
    known = {office.group.group_number for office in answer.offices if office.group}
    chapters = [result for result in results if result.group and result.group.is_chapter]
    if alone := [r for r in chapters if r.group and r.group.group_number not in known]:
        parts.append(
            "LOOK UP THE HEAD OFFICE. It isn't on the IRS's list of active nonprofits. If it has "
            f"lost its status, these have lost theirs with it:\n{_lines(alone)}"
        )
    for stands in Stands:
        if some := [result for result in results if result.stands is stands]:
            parts.append(f"{stands}:\n{_lines(some)}")

    late = (Stands.AT_RISK, Stands.UNCLEAR, Stands.NEW, Stands.BEHIND)
    if any(chapter.stands in late for chapter in chapters):
        parts.append(
            "If the head office files one return for all of its chapters, that covers them. Then "
            "they can look late here although they aren't."
        )
    to_file = [result for result in (*results, *offices) if result.stands in late]
    longer = [
        result
        for result in to_file
        if result.stands is Stands.AT_RISK
        and today < messages.OFFICE_REVIEW_DUE
        and (result.longer_form or (result.group and result.group.is_parent))
    ]
    if len(to_file) > len(longer):
        parts.append(messages.INSTRUCTIONS)
    if longer:
        parts.append(
            f"FOR A HEAD OFFICE, OR A GROUP WITH A LONGER FORM: {messages.OFFICE_INSTRUCTIONS}"
        )
    if any(result.stands in (Stands.UNCLEAR, Stands.LOST) for result in (*results, *offices)):
        parts.append(f"IF THE STATUS IS LOST\n\n{TEXTS['lost'].text}")
    parts.append(
        "You can look up all of this in the IRS's own search: "
        "https://www.irs.gov/charities-non-profits/search-for-tax-exempt-organizations\n"
        "Is something missing here, or wrong? Tell us, but please don't name a group: "
        f"{messages.PROJECT_URL}/issues/new?template=check.yml"
    )
    return "\n\n".join(parts) + "\n"


def _lines(results: Iterable[Result]) -> str:
    """The groups, the earliest day first."""
    return "\n".join(map(_line, sorted(results, key=lambda result: result.day or dt.date.max)))


def _line(result: Result) -> str:
    line = f"- {result.ein[:2]}-{result.ein[2:]}"
    if group := result.group:
        names = dict.fromkeys((group.name, messages.name_without_people(group)))
        line += f"  {', '.join(names)}, {group.city.title()}, {group.state}"
    return f"{line}: {result.says}" if result.says else line
