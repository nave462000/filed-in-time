"""Write the messages, from fixed wording and facts in the IRS files.

Everything a first message says about filing comes from filing_instructions.txt, which was checked
line by line against irs.gov. REVIEWED records which version was checked. Nothing a model writes
while the program runs ever goes into a message.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import tomllib
import unicodedata
from collections import Counter
from collections.abc import Sequence
from importlib import resources
from pathlib import Path
from typing import NamedTuple

from filed_in_time.deadlines import Month, loss_deadline
from filed_in_time.irs import Group
from filed_in_time.parents import Parent
from filed_in_time.report import BACKTEST_LAST_FILED
from filed_in_time.research import Target
from filed_in_time.risk import AtRisk

INSTRUCTIONS = (
    resources.files("filed_in_time").joinpath("filing_instructions.txt").read_text("utf-8").strip()
)
REVIEWED = "eac95b681457e3afad1e00308bd0785da99eeeac1aebeb321cf2f1d195d48385"
"""The SHA-256 of the instructions as last checked against irs.gov. A test compares them, so the
wording can't change without someone reading it again and updating this."""

OFFICE_INSTRUCTIONS = (
    resources.files("filed_in_time").joinpath("office_instructions.txt").read_text("utf-8").strip()
)
"""For a head office that's about to lose its own status. Most of those need a longer form."""
OFFICE_REVIEWED = "84c790c682b86c25f22fd6ea0fcecd75e8b909f65a13ca8b3000a4278fc6cde2"

OFFICE_REVIEW_DUE = dt.date(2027, 12, 1)
"""Each December, the IRS's system stops taking one more year. That text names the last one."""

CHAPTERS_LOSE_IT_TOO = (
    "https://www.irs.gov/charities-non-profits/automatic-exemption-revocation-for-nonfiling-"
    "treatment-of-subordinates-in-group-rulings"
)

PROJECT_URL = "https://github.com/nave462000/filed-in-time"
NOT_THE_IRS = "We aren't the IRS, and we aren't connected to it."
NEVER_ASKS = "We'll never ask you for money, logins or documents."
OPT_OUT = 'If you\'d rather not hear from us again, reply "stop".'


class Sender(NamedTuple):
    """The real person or group a message comes from."""

    name: str
    postal_address: str


UNKNOWN_SENDER = Sender("[sender's name]", "[sender's postal address]")
"""Stands in until the owner fills in data/sender.toml. A message holding it can't be approved."""


class Message(NamedTuple):
    subject: str
    body: str


def load_sender(data_dir: Path) -> Sender:
    path = data_dir / "sender.toml"
    if not path.exists():
        return UNKNOWN_SENDER
    values = tomllib.loads(path.read_text("utf-8"))
    return Sender(values["name"].strip(), values["postal_address"].strip())


def save_sender(data_dir: Path, sender: Sender) -> None:
    lines = [f"{key} = {json.dumps(value)}" for key, value in sender._asdict().items()]
    (data_dir / "sender.toml").write_text("\n".join(lines) + "\n", "utf-8")


HOW_CHAPTERS_FILE = {
    "chapters": (
        "Your guidance says each {chapter} files for itself. Could you pass this on to the ones "
        "that are still active?"
    ),
    "head office": (
        "Your guidance says your office files for its {chapters}. These have nothing on file for "
        "the last two years. Some may have closed. Could you check whether any are still active, "
        "and file for those?"
    ),
    "group return": (
        "Your latest Form 990 says it's a group return that covers all of your {chapters}, so "
        "they may be fine. But the IRS files don't show that. They still list these as last "
        "filing for {last_filed}, and {lost} of your other {chapters} lost their status on "
        "{lost_on}.\n\n"
        "One possible reason: the IRS says a group return needs its own EIN, separate from the "
        "parent's (Rev. Proc. 2026-8, section 4.07, "
        "https://www.irs.gov/irb/2026-04_IRB#REV-PROC-2026-8). Yours was filed under your main "
        "EIN. Could you ask the IRS whether each {chapter} has been credited? Its number for "
        "nonprofits is 877-829-5500."
    ),
    "unknown": (
        "Could you check which of these are still active, and make sure someone files for each "
        "one that is?"
    ),
}
"""What to ask, depending on who files for a parent's chapters."""


def to_parent(
    parent: Parent,
    name: str,
    chapters: str,
    who_files: str,
    sender: Sender,
    as_of: dt.date,
    note: str = "",
    first_sent: dt.date | None = None,
) -> Message:
    """One email to a head office, listing its own chapters and no one else's.

    `chapters` is what the parent calls them, in the plural: clubs, councils, posts. `note` is one
    more sentence of fact about this parent, for the owner to check like the rest. `first_sent`
    makes it a reminder.
    """
    chapter = chapters.removesuffix("s")
    count = len(parent.at_risk)
    them, are, their, these = (
        (chapter, "is", "its", "this") if count == 1 else (chapters, "are", "their", "these")
    )
    listed = sorted(
        parent.at_risk, key=lambda c: (c.due, c.group.state, c.group.city, c.group.chapter)
    )
    request = HOW_CHAPTERS_FILE[who_files].format(
        chapter=chapter,
        chapters=chapters,
        last_filed=" or ".join(map(str, sorted({c.last_filed.year for c in listed}))),
        lost=parent.lost,
        lost_on=long_date(loss_deadline(BACKTEST_LAST_FILED).due),
    )

    parts = [
        *_opening(first_sent),
        f"{count} {name} {them} {are} on course to lose {their} federal tax-exempt status"
        f"{_deadlines(listed)}. That's what public IRS files show as of {long_date(as_of)}. "
        f"The {them} {are} listed at the end of this email.",
        " ".join(filter(None, [request, note])),
        *_patterns(parent, chapters),
    ]
    if who_files != "group return":
        parts += [
            f"One filing for each {chapter}, before its deadline, is enough to stop this. After "
            "that, it would have to apply to the IRS again and pay a fee.",
            INSTRUCTIONS,
        ]
    parts += [
        about_us(_found(f"{these} {them}", as_of), sender),
        f"THE {count} {them.upper()}\n\n" + "\n".join(map(_line, listed)),
    ]
    last = long_date(listed[-1].due)
    subject = f"{count} {name} {them} could lose {their} tax-exempt status by {last}"
    return Message(_titled(subject, first_sent), "\n\n".join(parts) + "\n")


def is_about_the_office(message: Message) -> bool:
    """Whether it tells a head office about its own status, even if someone has edited it."""
    heading, body = OFFICE_INSTRUCTIONS.partition("\n")[0], message.body
    return heading in body or (CHAPTERS_LOSE_IT_TOO in body and "is on course to lose its" in body)


def to_head_office(
    office: AtRisk,
    count: int,
    name: str,
    chapters: str,
    sender: Sender,
    as_of: dt.date,
    note: str = "",
    first_sent: dt.date | None = None,
    was_told: bool = True,
) -> Message:
    """One email to a head office that's about to lose its own status, and its chapters' with it.

    It names no chapter, even if some are behind themselves. This matters more. `count` says how
    many chapters there are. `chapters`, `note` and `first_sent` are the same as for `to_parent`.
    `was_told` says whether the first message was about this too, or only about chapters.
    """
    due, ein = long_date(office.due), f"{office.group.ein[:2]}-{office.group.ein[2:]}"
    chapter = chapters.removesuffix("s")
    which = "both" if count == 2 else f"all {count}"
    whose, lose, have, share = (
        (f"your {chapter}", "its status", "it has", "it shares")
        if count == 1
        else (f"{which} of your {chapters}", "theirs", "they have", "they share")
    )
    parts = [
        *_opening(first_sent, about="this" if was_told else f"some of your {chapters}"),
        f"{name} (EIN {ein}) is on course to lose its federal tax-exempt status on {due}. That's "
        f"what public IRS files show as of {long_date(as_of)}. The last yearly return they have "
        f"from it is for {year(office.last_filed)}. After three missed returns in a row, the "
        "status ends automatically.",
        f"With it, {whose} would lose {lose} too, even if {have} filed every year. That's because "
        f"{share} your group exemption. The IRS explains it here: {CHAPTERS_LOSE_IT_TOO}",
        *filter(None, [note]),
        OFFICE_INSTRUCTIONS,
        about_us(_found("your organization", as_of), sender),
    ]
    subject = f"You and {whose} could lose your tax-exempt status on {due}"
    return Message(_titled(subject, first_sent), "\n\n".join(parts) + "\n")


def to_group(
    target: Target, name: str, found_on: str, sender: Sender, first_sent: dt.date | None = None
) -> Message:
    """One email to one group, at an address found on the site `found_on`.

    `first_sent` makes it a reminder.
    """
    due = long_date(target.due)
    place = f"{target.city.title()}, {target.state}"
    ein = f"{target.ein[:2]}-{target.ein[2:]}"
    parts = [
        *_opening(first_sent),
        f"{name} (EIN {ein}, {place}) is on course to lose its federal tax-exempt status on {due}, "
        "because the IRS has no recent yearly filing from it. The last one on file is for "
        f"{year(target.last_filed)}. That's what public IRS files show as of "
        f"{long_date(target.as_of)}.",
        "One filing before that date is enough to stop this. After that, the group would have to "
        "apply to the IRS again and pay a fee.",
        "If someone else handles the group's paperwork, could you pass this on to them?",
        INSTRUCTIONS,
        about_us(
            _found("your group", target.as_of, f"We found this address on {found_on}."), sender
        ),
    ]
    subject = f"{name} could lose its tax-exempt status on {due}"
    return Message(_titled(subject, first_sent), "\n\n".join(parts) + "\n")


def _opening(first_sent: dt.date | None, about: str = "this") -> list[str]:
    if first_sent is None:
        return ["Hello,"]
    news = "" if about == "this" else "This is about your own organization. "
    return [
        "Hello,",
        f"We wrote to you about {about} on {long_date(first_sent)}. {news}This is the only "
        "reminder we'll send.",
    ]


def _titled(subject: str, first_sent: dt.date | None) -> str:
    return f"Reminder: {subject}" if first_sent else subject


_SMALL_WORDS = {"a", "an", "and", "at", "for", "in", "of", "on", "or", "the", "to", "with"}
_INITIALS = {
    "PTA",
    "PTO",
    "VFW",
    "USA",
    "US",
    "YMCA",
    "YWCA",
    "LGBTQ",
    "II",
    "III",
    "IV",
    "SF",
    "LA",
}


def tidy_name(name: str) -> str:
    """The IRS writes names in capitals. This is a first guess at how the group would."""
    words = []
    for word in name.split():
        if word in _INITIALS:
            words.append(word)
        elif word.lower() in _SMALL_WORDS and words:
            words.append(word.lower())
        else:
            words.append(word.capitalize())
    return " ".join(words)


def _deadlines(listed: Sequence[AtRisk]) -> str:
    """When they're due, with a count for each date if there are several."""
    counts = sorted(Counter(chapter.due for chapter in listed).items())
    if len(counts) == 1:
        return f" on {long_date(counts[0][0])}"
    each = [f"{number} on {long_date(due)}" for due, number in counts]
    return f": {', '.join(each[:-1])} and {each[-1]}"


def _patterns(parent: Parent, chapters: str) -> list[str]:
    """Things the head office may not know that show up only across all its chapters."""
    found = []
    place, together = parent.shared_city()
    count = len(parent.at_risk)
    if count >= 10 and together * 2 >= count:
        which = f"All {count}" if together == count else f"{together} of the {count}"
        found.append(
            f"{which} are registered in {place}, so that's where the IRS sends its reminders."
        )
    behind = parent.chapters - parent.up_to_date - count
    if behind * 4 >= parent.chapters:
        found.append(
            f"Another {behind} of your {parent.chapters} {chapters} have nothing on file for the "
            "last full year either, so they could be next."
        )
    return [" ".join(found)] if found else []


def _found(subject: str, as_of: dt.date, source: str = "") -> str:
    found = f"We found {subject} in public IRS files dated {long_date(as_of)}."
    return (
        f"{' '.join(filter(None, [found, source]))} New filings take weeks to show up in those "
        "files, so please ignore this if it's already done."
    )


def about_us(why: str, sender: Sender) -> str:
    """Ends every message: who we are, why we wrote, how to stop us, and a real name and address."""
    return (
        "WHO WE ARE\n\n"
        "Filed in Time is an independent, open-source project that looks for small nonprofits "
        f"about to lose their status for not filing: {PROJECT_URL}\n"
        f"{NOT_THE_IRS} {NEVER_ASKS}\n\n"
        f"{why}\n\n"
        f"{OPT_OUT}\n\n"
        f"{sender.name}\n{sender.postal_address}"
    )


def _line(chapter: AtRisk) -> str:
    group = chapter.group
    return (
        f"- {name_without_people(group)}, {group.city.title()}, {group.state}, EIN "
        f"{group.ein[:2]}-{group.ein[2:]}: last filed for {year(chapter.last_filed)}, due "
        f"{long_date(chapter.due)}"
    )


def name_without_people(group: Group) -> str:
    """A name for a group that's never a person's.

    For a chapter, the IRS's second name line usually starts with its number, which is all a head
    office needs. What follows is sometimes a volunteer's name, so it's left out.
    """
    if not group.is_chapter:
        return group.name
    number = re.match(r"\d+", group.chapter)
    return f"No. {number.group()}" if number else group.chapter or group.name


def year(year_end: Month) -> str:
    if year_end.month == 12:
        return str(year_end.year)
    return f"the year ending {dt.date(year_end.year, year_end.month, 1):%B %Y}"


def long_date(day: dt.date) -> str:
    return f"{day:%B} {day.day}, {day.year}"


_URL = re.compile(r"https?://[^\s)>\]]+")
_ALLOWED_LINK = re.compile(r"https://(www|sa\.www4)\.irs\.gov/\S+|" + re.escape(PROJECT_URL))
_PLACEHOLDER = re.compile(r"\[[^\]\n]*\]|\{[^}\n]*\}")
_ASKS_FOR = re.compile(
    r"password|social security|\bssn\b|credit card|bank account|gift card|wire transfer|"
    r"\bdonat|\binvoice|\bpay us\b|send us (your|the|a)\b",
    re.IGNORECASE,
)


def problems(message: Message, as_of: dt.date) -> list[str]:
    """Reasons a message must not go out, whoever wrote or edited it."""
    text = f"{message.subject}\n{message.body}"
    found = [
        reason
        for reason, required in (
            ("It doesn't say it isn't from the IRS.", NOT_THE_IRS),
            ("It doesn't promise never to ask for money, logins or documents.", NEVER_ASKS),
            ("It doesn't say how to opt out.", OPT_OUT),
            ("It doesn't say what date the IRS files are from.", long_date(as_of)),
        )
        if required not in message.body
    ]
    to_office = is_about_the_office(message)
    for reviewed, is_in_it in (
        (INSTRUCTIONS, INSTRUCTIONS.partition("\n")[0] in text),
        (OFFICE_INSTRUCTIONS, to_office),
    ):
        if is_in_it and reviewed not in message.body:
            found.append("The filing instructions aren't the reviewed text, word for word.")
    if to_office and as_of >= OFFICE_REVIEW_DUE:
        found.append("Its advice names form years, and the IRS's system takes other ones by now.")
    found += [
        f"It links to {url}, which isn't irs.gov or this project."
        for url in _URL.findall(text)
        if not _ALLOWED_LINK.fullmatch(url.rstrip(".,"))
    ]
    found += [f"It still has a blank to fill in: {gap}" for gap in _PLACEHOLDER.findall(text)]
    found += [f'It seems to ask for something: "{word}"' for word in _requests(message.body)]
    if message.subject != " ".join(message.subject.split()) or not message.subject.isprintable():
        found.append("Its subject isn't one line of ordinary text.")
    if any(unicodedata.category(c) in ("Cc", "Cs") and c not in "\n\t" for c in message.body):
        found.append("It has a hidden character that can't be sent.")
    return found


_WORD = r"[a-z0-9!#$%&'*+/=?^_`{|}~-]+"
_EMAIL = re.compile(
    rf"{_WORD}(\.{_WORD})*@([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+([a-z]{{2,}}|xn--[a-z0-9-]+)",
    re.IGNORECASE | re.ASCII,
)


def is_email_address(text: str) -> bool:
    """Whether this is one complete address, in the plain form every mail server takes.

    Rarer forms, such as office(main)@x.example, can reach someone else than they seem to.
    """
    return len(text) <= 254 and _EMAIL.fullmatch(text) is not None


def same_address(text: str) -> str:
    """The same for two ways of writing one address, so they can be compared."""
    text = text.strip().lower()
    if text.startswith(("http://", "https://")):
        text = text.partition("://")[2].removeprefix("www.").partition("#")[0].rstrip("/")
    return text


def fingerprint(channel: str, address: str, message: Message) -> str:
    """Identifies one exact text to one exact recipient. Change either and it's different."""
    exact = json.dumps([channel, address, message.subject, message.body])
    return hashlib.sha256(exact.encode("utf-8")).hexdigest()


def _requests(body: str) -> Sequence[str]:
    return [match.group() for match in _ASKS_FOR.finditer(body)]
