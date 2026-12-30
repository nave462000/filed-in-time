"""Decide whether an approved message may go out now, and send it at most once.

Approval is only the first condition. The person may have answered since, asked us to stop, or
filed. Every rule here applies to each message at the moment it would go.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import time
from collections.abc import Callable, Sequence, Set
from email.errors import MessageError
from functools import cache
from pathlib import Path
from typing import NamedTuple

from filed_in_time import irs, mail, risk, screening, sources, trial
from filed_in_time.deadlines import day_to_give
from filed_in_time.irs import Group
from filed_in_time.mail import Mailer, RefusedError, Settings
from filed_in_time.messages import (
    OFFICE_REVIEW_DUE,
    UNKNOWN_SENDER,
    Sender,
    is_about_the_office,
    long_date,
    same_address,
)
from filed_in_time.risk import Status
from filed_in_time.screening import Screen
from filed_in_time.sources import CachedFile
from filed_in_time.store import (
    BY_HAND,
    MADE_UP,
    REMINDER,
    THEY_SAID_STOP,
    Draft,
    Kind,
    Sent,
    Standing,
    Store,
)

BEFORE_A_REMINDER = dt.timedelta(days=21)
OLDEST_FILES = dt.timedelta(days=45)
"""The IRS updates its files monthly. Past this, someone may have filed without us knowing."""


_NO_OFFICE = "its head office isn't on the IRS's list of active nonprofits"
_OFFICE_CLOSED = "its head office has told the IRS that it has closed"

_LONGEST_SEND = dt.timedelta(minutes=10)
"""Far longer than one message can take, with every step limited to half a minute."""

_GAP = 30.0
"""Seconds between messages, so they leave at the pace of a person."""


def refresh_standings(data_dir: Path, store: Store) -> dt.date:
    """Look up every group we've drafted for or researched, unless that's done for these files.

    One that the files don't have is noted as such, so an earlier answer can't linger. The groups
    and parent organizations that a public authority has acted against are noted as well. Returns
    the date of the older of the two IRS files that say who is at risk.
    """
    while True:
        files = _Files.newest(data_dir)
        mark, known = files.mark(), store.standings()
        wanted, parents = store.subjects(), store.parents()
        if all(ein in known and known[ein].files == mark for ein in wanted) and all(
            store.screened_on(f"parent:{number}") for number in parents
        ):
            return files.as_of
        standings, left_out, deadlines = _look_up(
            files, wanted, parents, screening.load(data_dir), mark
        )
        # If newer files came in while we were reading, another window may be done with those. Then
        # what we've found is out of date, and mustn't replace it.
        if _Files.newest(data_dir).mark() == mark:
            # The standings come last. They're what says that all of this is done.
            store.save_screening(left_out, min(file.checked for file in files.lists).date())
            store.save_deadlines(deadlines)
            store.save_standings(standings)


class _Files(NamedTuple):
    """The files that say who may hear from us."""

    epostcards: CachedFile
    active: tuple[CachedFile, ...]
    lists: tuple[CachedFile, ...]
    own_list: Path

    @classmethod
    def newest(cls, data_dir: Path) -> _Files:
        return cls(
            sources.latest(sources.EPOSTCARDS, data_dir),
            tuple(sources.latest(source, data_dir) for source in sources.ACTIVE_LIST),
            tuple(sources.latest(source, data_dir) for source in sources.LISTS),
            screening.own_list(data_dir),
        )

    @property
    def as_of(self) -> dt.date:
        return min(file.published for file in (self.epostcards, *self.active))

    def mark(self) -> str:
        """Changes with any new file, not only the oldest, and with an update of this program."""
        every = (self.epostcards, *self.active, *self.lists)
        marks = [f"{file.published}/{file.checked.timestamp():.0f}" for file in every]
        own = self.own_list.stat().st_mtime_ns if self.own_list.exists() else 0
        return " ".join([*marks, str(own), _program()])


@cache
def _program() -> str:
    """A mark that changes with this program, so that a corrected rule reaches everyone."""
    code = b"".join(path.read_bytes() for path in sorted(Path(__file__).parent.glob("*.py")))
    return hashlib.sha256(code).hexdigest()[:8]


def _look_up(
    files: _Files, wanted: Set[str], parents: Set[str], screen: Screen, mark: str
) -> tuple[dict[str, Standing], dict[str, str], dict[str, dt.date | None]]:
    """How each group stands, why nobody may write to an organization (or a blank if we may), and
    the deadline that a message has to give. A parent organization has one if its head office does.
    """
    groups: dict[str, Group] = {}
    # A parent organization goes by what's known about its head office.
    offices: dict[str, list[Group]] = {f"parent:{number}": [] for number in parents}
    for group in irs.read_groups(file.path for file in files.active):
        if group.ein in wanted:
            groups[group.ein] = group
        if group.is_parent and group.group_number in parents:
            offices[f"parent:{group.group_number}"].append(group)
    everyone = {office.ein for found in offices.values() for office in found} | wanted
    filings = {f.ein: f for f in irs.read_filings(files.epostcards.path) if f.ein in everyone}

    standings: dict[str, Standing] = {}
    left_out: dict[str, str] = {}
    deadlines: dict[str, dt.date | None] = dict.fromkeys(offices)
    for ein in wanted:
        filing, found = filings.get(ein), groups.get(ein)
        if found and found.is_parent:
            status, last_filed = risk.assess_by_any_form(found, filing)
        else:
            status = risk.assess(filing, found) if filing else Status.MISSING
            last_filed = filing.year_end if filing else None
        is_parent = found is not None and found.is_parent
        standings[ein] = Standing(status, last_filed, files.as_of, is_parent, mark)
        left_out[f"group:{ein}"] = screen.first_reason([found] if found else []) or ""
        if found and last_filed:
            deadlines[f"group:{ein}"] = day_to_give(last_filed, found.tax_year_ends_in, files.as_of)
    for who, theirs in offices.items():
        # Nobody can say anything about a head office that isn't there. It may have lost its status.
        left_out[who] = (screen.first_reason(theirs) or "") if theirs else _NO_OFFICE
        for office in theirs:
            status, last_filed = risk.assess_by_any_form(office, filings.get(office.ein))
            if status is Status.CLOSED:
                left_out[who] = _OFFICE_CLOSED
            if status is Status.AT_RISK and last_filed:
                due = day_to_give(last_filed, office.tax_year_ends_in, files.as_of)
                deadlines[who] = min(due, deadlines[who] or due)
    return standings, left_out, deadlines


def reasons_to_wait(
    draft: Draft, store: Store, today: dt.date, newest: dt.date | None, sender: Sender
) -> list[str]:
    """Everything that stops this message from going out now. Empty means it may.

    `newest` is the date of the IRS files here, if there are any.
    """
    reasons = []
    if not store.is_approved(draft):
        reasons.append("You haven't approved this exact text and address.")
    if earlier := store.sent(draft.key):
        reasons.append(
            f"It was being sent on {long_date(earlier.day)} and may have gone out. Its page asks "
            "you about that."
            if earlier.state == "started"
            else f"It went out on {long_date(earlier.day)}."
        )
    why = store.why_never(draft.organization_key, draft.address)
    # Someone who wrote to us can be answered, unless what they wrote was to stop.
    if why == THEY_SAID_STOP or (why and not draft.is_answer):
        reasons.append(
            f"This organization or address must be left alone: {why}. If that's a mistake, correct "
            "it on the Replies page."
        )
    if sender.name not in draft.message.body or sender.postal_address not in draft.message.body:
        reasons.append("It isn't signed with the name and postal address in data/sender.toml.")
    if draft.is_answer:
        reply = store.reply(draft.reply_number)
        if reply is None or reply.from_address != draft.address.lower():
            reasons.append("An answer can only go to the address that wrote to us.")
        elif reply.organization != draft.organization_key:
            reasons.append("The email it answers has turned out to be about someone else.")
        return reasons

    whom, _, number = draft.organization_key.partition(":")
    checked = store.screened_on(draft.organization_key)
    if left_out := store.left_out().get(draft.organization_key):
        reasons.append(f"This organization is left out, because {left_out}.")
    elif checked is None or today - checked > OLDEST_FILES:
        reasons.append(
            "It hasn't been checked against recent lists of who to leave out. "
            "Run: filed-in-time fetch"
        )
    if whom == "group" and not store.holds_up(number):
        reasons.append("You haven't confirmed its contact on the Research tab.")
    if store.has_answered(draft.organization_key):
        reasons.append("They've been in touch, so no more outreach. See the Replies page.")
    elif store.has_unread(draft.address):
        reasons.append("The Replies page has an unread email from this address, or about it.")
    if store.unplaced():
        reasons.append(
            "The Replies page has an email that isn't matched to anyone. It could be them."
        )
    if draft.is_reminder:
        reasons += _reminder(draft, store, today)
    if is_about_the_office(draft.message):
        if draft.due <= today:
            reasons.append("Its deadline has passed.")
        if today >= OFFICE_REVIEW_DUE:
            reasons.append("Its advice is out of date by now, and has to be checked first.")
    elif draft.due <= today:
        reasons.append(f"Its first deadline has passed. {_again(draft)}")
    if whom == "parent" and (barred := _barred(draft, store)):
        reasons.append(
            f"Left out by now: {barred} of its {len(draft.subjects)} groups. {_again(draft)}"
        )
    if whom == "parent":
        reasons += _office_first(draft, store, today)
    reasons += _out_of_date(draft, store, today, newest)
    reasons += trial.reasons_to_wait(draft, store, today)
    if problem := too_many_bounces(store):
        reasons.append(problem)
    return reasons


def _again(draft: Draft) -> str:
    return f"Write it again with --{'remind' if draft.is_reminder else 'draft'} --replace."


def _office_first(draft: Draft, store: Store, today: dt.date) -> list[str]:
    """Whether the head office may lose its own status before the last chapter in an email does.

    Then all of its chapters would lose theirs with it, so it has to hear about that instead.
    """
    office = store.deadline(draft.organization_key)
    days = [store.deadline(f"group:{subject.ein}") for subject in draft.subjects]
    last = max(filter(None, days), default=None)
    if is_about_the_office(draft.message) or not office or not last or office > last:
        return []
    if office < today:
        return [
            f"The head office's own deadline was {long_date(office)}. If it has lost its status, "
            "so have all of its chapters."
        ]
    return [
        f"The head office may lose its own status on {long_date(office)}, and all of its chapters "
        f"theirs with it. That comes first. {_again(draft)}"
    ]


def _barred(draft: Draft, store: Store) -> int:
    """How many of the groups in a message to a parent organization nobody may write to."""
    left_out = store.left_out()
    return sum(f"group:{subject.ein}" in left_out for subject in draft.subjects)


def _reminder(draft: Draft, store: Store, today: dt.date) -> list[str]:
    first = store.sent(draft.organization_key)
    if first is None or first.state != "sent":
        return ["The first message hasn't gone out, as far as we know."]
    if today - first.day < BEFORE_A_REMINDER:
        return [f"It's less than {BEFORE_A_REMINDER.days} days since the first message."]
    if same_address(first.address) != same_address(draft.address):
        return [f"A reminder goes where the first message went: {first.address}"]
    return []


def due_a_reminder(store: Store, today: dt.date) -> dict[str, Sent]:
    """The first message to each organization that hasn't answered it in three weeks."""
    return {
        send.organization: send
        for send in store.sends()
        if send.state == "sent"
        and today - send.day >= BEFORE_A_REMINDER
        and not store.sent(send.organization + REMINDER)
        and not store.has_answered(send.organization)
        and not store.why_never(send.organization, send.address)
    }


def _out_of_date(draft: Draft, store: Store, today: dt.date, newest: dt.date | None) -> list[str]:
    """Whether any group in the message may no longer need it."""
    if newest is None or today - newest > OLDEST_FILES:
        age = f"The IRS files here are from {long_date(newest)}" if newest else "No IRS files here"
        return [f"{age}, so someone may have filed since. Run: filed-in-time fetch"]
    if newest - draft.as_of > OLDEST_FILES:
        return [f"It gives IRS files from {long_date(draft.as_of)}, too long ago. {_again(draft)}"]
    if not draft.subjects:
        return [f"It doesn't record which groups it's about. {_again(draft)}"]
    if any(subject.due is None for subject in draft.subjects):
        return [f"An older version wrote it, and its deadlines may be wrong. {_again(draft)}"]
    changed = store.out_of_date(draft.key, newest)
    if not changed:
        moved = sum(store.deadline(f"group:{s.ein}") not in (None, s.due) for s in draft.subjects)
        if not moved:
            return []
        which = "Its deadline" if len(draft.subjects) == 1 else f"The deadline of {moved} of them"
        return [f"{which} has changed since this was written. {_again(draft)}"]
    if is_about_the_office(draft.message):
        return [f"The head office has filed or left the IRS list since. {_again(draft)}"]
    if len(draft.subjects) == 1:
        return ["The group has filed or left the IRS list since, so it doesn't need this."]
    return [
        f"{changed} of its {len(draft.subjects)} groups have filed or left the IRS list since. "
        f"{_again(draft)}"
    ]


def too_many_bounces(store: Store) -> str:
    """A halt for everything, if more than 1 in 20 messages have failed to arrive.

    It lifts once the owner has looked at each failure and marked it as dealt with.
    """
    failed, tried = store.failures()
    if failed >= 3 and failed * 20 > tried:
        return f"{failed} of {tried} messages didn't arrive. Look at those first."
    return ""


class Outlook(NamedTuple):
    ready: list[Draft]
    by_hand: list[Draft]
    """Ready too, but for a web form, which only the owner can fill in."""
    waiting: list[tuple[Draft, list[str]]]


def outlook(store: Store, today: dt.date, newest: dt.date | None, sender: Sender) -> Outlook:
    """Sort the approved drafts that haven't gone out by whether they may go now.

    Any that a mail server has turned down before come last, so they can't hold up the others.
    """
    result = Outlook([], [], [])
    for draft in sorted(store.approved(), key=lambda draft: store.was_refused(draft.key)):
        sent = store.sent(draft.key)
        if sent and sent.state == "sent":
            continue
        if reasons := reasons_to_wait(draft, store, today, newest, sender):
            result.waiting.append((draft, reasons))
        else:
            (result.ready if draft.channel == "email" else result.by_hand).append(draft)
    return result


def to_text(outlook: Outlook) -> str:
    """The same, for the owner to read in the terminal."""
    lines = [
        f"{len(outlook.ready)} can go out by email now, {len(outlook.by_hand)} through a web form, "
        f"and {len(outlook.waiting)} have to wait."
    ]
    sections = (
        ("By email", [f"{d.organization}: {d.address}" for d in outlook.ready]),
        (
            "Through a web form. Fill these in yourself, then say so on the review page",
            [f"{d.organization}: {d.address}" for d in outlook.by_hand],
        ),
        ("Waiting", [f"{d.organization}: {' '.join(reasons)}" for d, reasons in outlook.waiting]),
    )
    for title, items in sections:
        if items:
            lines += ["", title, *(f"- {item}" for item in items)]
    return "\n".join(lines) + "\n"


def send_all(
    store: Store,
    mailer: Mailer,
    drafts: Sequence[Draft],
    sender: Sender,
    settings: Settings,
    today: dt.date,
    look_up: Callable[[], dt.date],
    say: Callable[[str], None] = print,
    pause: Callable[[float], None] = time.sleep,
) -> int:
    """Send up to the daily limit. Returns how many went out.

    Each message is checked again just before it goes, on the newest files, which `look_up` goes
    through. It's put together completely and recorded first, so if the connection breaks at the
    wrong moment, nothing is ever sent a second time by itself. If the server refuses anything but
    a dead address, the run stops, because the problem is probably ours.
    """
    check_ready(settings, sender)
    count = 0
    for draft in drafts:
        if store.sent_today() >= settings.daily_limit:
            say(f"That's {settings.daily_limit} today, the daily limit.")
            break
        if count:
            pause(_GAP)
        if draft.channel != "email" or reasons_to_wait(draft, store, today, look_up(), sender):
            continue
        message_id = mail.new_message_id(settings)
        try:
            email = mail.compose(draft, sender, settings, message_id, _answers(draft, store))
            raw = email.as_bytes()
        except (ValueError, MessageError) as error:
            say(f"Not sent: {draft.organization}. It can't be made into an email: {error}")
            continue
        if not store.start_send(draft, message_id, limit=settings.daily_limit):
            continue
        try:
            mailer.send(draft.address, raw)
        except RefusedError as error:
            store.finish_send(message_id, "refused", str(error))
            if not error.bad_address:
                raise
            store.save_reply(
                f"<refused.{message_id.strip('<>')}{MADE_UP}",
                draft.organization_key,
                "",
                _now(),
                "The mail server turned it down",
                str(error),
                Kind.BOUNCED,
                failed_address=draft.address,
            )
            say(f"Refused: {draft.organization}. {error}")
            continue
        _finish(store, draft, message_id)
        count += 1
        say(f"Sent: {draft.organization}")
    return count


def check_ready(settings: Settings, sender: Sender) -> None:
    """Refuse to send at all unless the owner has turned it on, under an honest name."""
    if settings.enabled is not True:
        raise mail.MailError("sending is off. docs/sending.md explains how to turn it on")
    if set(sender) & set(UNKNOWN_SENDER):
        raise mail.MailError("nobody has signed the messages. Do that on the review page first")
    mail.check_identity(sender, settings)


def _finish(store: Store, draft: Draft, message_id: str) -> None:
    store.finish_send(message_id, "sent")
    if draft.is_answer:
        store.finish_reply(draft.reply_number)


def record_by_hand(store: Store, draft: Draft) -> bool:
    """Note that the owner sent an approved message themselves, such as through a web form.

    That counts even if a reason to wait has come up since. What went out has to be on record, or it
    could go out again. Returns False if it wasn't approved, or is on record already.
    """
    message_id = f"{BY_HAND}{draft.fingerprint[:32]}{MADE_UP}"
    if not store.is_approved(draft) or not store.start_send(draft, message_id, method="by hand"):
        return False
    _finish(store, draft, message_id)
    return True


def is_in_progress(send: Sent) -> bool:
    """Whether a message may still be on its way, so it's too early to ask if it went out."""
    return send.state == "started" and _now() - send.started_at < _LONGEST_SEND


def _now() -> dt.datetime:
    return dt.datetime.now(tz=dt.UTC)


def settle_unknown(store: Store, draft: Draft, went_out: bool) -> None:
    """Record what the owner found out about a message that was cut off while sending."""
    send = store.sent(draft.key)
    if send and send.state == "started" and not is_in_progress(send):
        store.finish_send(
            send.message_id, "sent" if went_out else "refused", "settled by the owner"
        )


def _answers(draft: Draft, store: Store) -> str:
    """The Message-ID of the reply an answer belongs to, so mail programs thread them."""
    reply = store.reply(draft.reply_number) if draft.is_answer else None
    return "" if reply is None or reply.message_id.endswith(MADE_UP) else reply.message_id
