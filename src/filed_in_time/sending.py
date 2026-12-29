"""Decide whether an approved message may go out now, and send it at most once.

Approval is only the first condition. The person may have answered since, asked us to stop, or
filed. Every rule here applies to each message at the moment it would go.
"""

from __future__ import annotations

import datetime as dt
import time
from collections.abc import Callable, Sequence
from email.errors import MessageError
from pathlib import Path
from typing import NamedTuple

from filed_in_time import irs, mail, risk, sources, trial
from filed_in_time.mail import Mailer, RefusedError, Settings
from filed_in_time.messages import UNKNOWN_SENDER, Sender, long_date, same_address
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

_WRITE_AGAIN = "Write it again with --draft --replace."

_LONGEST_SEND = dt.timedelta(minutes=10)
"""Far longer than one message can take, with every step limited to half a minute."""

_GAP = 30.0
"""Seconds between messages, so they leave at the pace of a person."""


def refresh_standings(data_dir: Path, store: Store) -> dt.date:
    """Look up every group we've drafted for or researched, unless that's done for these files.

    One that the files don't have is noted as such, so an earlier answer can't linger. Returns the
    date of the older of the two IRS files that say who is at risk.
    """
    epostcards = sources.latest(sources.EPOSTCARDS, data_dir)
    active = [sources.latest(source, data_dir) for source in sources.ACTIVE_LIST]
    as_of = min(file.published for file in (epostcards, *active))
    # Any of them changing matters, not just the oldest one.
    files = " ".join(str(file.published) for file in (epostcards, *active))
    known = store.standings()
    wanted = store.subjects()
    if any(ein not in known or known[ein].files != files for ein in wanted):
        filings = {f.ein: f for f in irs.read_filings(epostcards.path) if f.ein in wanted}
        groups = {g.ein: g for g in irs.read_groups(f.path for f in active) if g.ein in wanted}
        standings = {}
        for ein in wanted:
            filing, group = filings.get(ein), groups.get(ein)
            standings[ein] = Standing(
                risk.assess(filing, group) if filing else risk.Status.MISSING,
                filing.year_end if filing else None,
                as_of,
                group is not None and group.is_parent,
                files,
            )
        store.save_standings(standings)
    return as_of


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

    whom, _, ein = draft.organization_key.partition(":")
    if whom == "group" and not store.holds_up(ein):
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
    if draft.due <= today:
        reasons.append(f"Its first deadline has passed. {_WRITE_AGAIN}")
    reasons += _out_of_date(draft, store, today, newest)
    reasons += trial.reasons_to_wait(draft, store, today)
    if problem := too_many_bounces(store):
        reasons.append(problem)
    return reasons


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
        return [f"It gives IRS files from {long_date(draft.as_of)}, too long ago. {_WRITE_AGAIN}"]
    if not draft.subjects:
        return [f"It doesn't record which groups it's about. {_WRITE_AGAIN}"]
    changed = store.out_of_date(draft.key, newest)
    if not changed:
        return []
    if len(draft.subjects) == 1:
        return ["The group has filed or left the IRS list since, so it doesn't need this."]
    return [
        f"{changed} of its {len(draft.subjects)} groups have filed or left the IRS list since. "
        f"{_WRITE_AGAIN}"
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
    newest: dt.date,
    say: Callable[[str], None] = print,
    pause: Callable[[float], None] = time.sleep,
) -> int:
    """Send up to the daily limit. Returns how many went out.

    Each message is checked again just before it goes. It's put together completely and recorded
    first, so if the connection breaks at the wrong moment, nothing is ever sent a second time by
    itself. If the server refuses anything but a dead address, the run stops, because the problem
    is probably ours.
    """
    check_ready(settings, sender)
    count = 0
    for draft in drafts:
        if store.sent_today() >= settings.daily_limit:
            say(f"That's {settings.daily_limit} today, the daily limit.")
            break
        if count:
            pause(_GAP)
        if draft.channel != "email" or reasons_to_wait(draft, store, today, newest, sender):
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
