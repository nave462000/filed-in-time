"""Decide whether an approved message may go out now, and send it at most once.

Approval is only the first condition. The person may have answered since, asked us to stop, or
filed. Every rule here applies to each message at the moment it would go.
"""

from __future__ import annotations

import datetime as dt
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import NamedTuple

from filed_in_time import irs, mail, risk, sources, trial
from filed_in_time.mail import Mailer, RefusedError, Settings
from filed_in_time.messages import Sender, long_date
from filed_in_time.store import REMINDER, Draft, Kind, Standing, Store

BEFORE_A_REMINDER = dt.timedelta(days=21)
OLDEST_FILES = dt.timedelta(days=45)
"""The IRS updates its files monthly. Past this, someone may have filed without us knowing."""

_WRITE_AGAIN = "Write it again with --draft --replace."

_GAP = 30.0
"""Seconds between messages, so they leave at the pace of a person."""


def newest_files(data_dir: Path) -> dt.date:
    """The date of the older of the two IRS files that say who is at risk."""
    wanted = (sources.EPOSTCARDS, *sources.ACTIVE_LIST)
    return min(sources.latest(source, data_dir).published for source in wanted)


def refresh_standings(data_dir: Path, store: Store) -> dt.date:
    """Look up every group we've drafted for in the newest IRS files, unless that's done."""
    newest = newest_files(data_dir)
    known = store.standings()
    wanted = store.subjects()
    if any(ein not in known or known[ein].as_of < newest for ein in wanted):
        epostcards = sources.latest(sources.EPOSTCARDS, data_dir).path
        filings = {f.ein: f for f in irs.read_filings(epostcards) if f.ein in wanted}
        active = [sources.latest(source, data_dir).path for source in sources.ACTIVE_LIST]
        groups = {g.ein: g for g in irs.read_groups(active) if g.ein in wanted}
        store.save_standings(
            {
                ein: Standing(risk.assess(filing, groups.get(ein)), filing.year_end, newest)
                for ein, filing in filings.items()
            }
        )
    return newest


def reasons_to_wait(
    draft: Draft, store: Store, today: dt.date, newest: dt.date | None
) -> list[str]:
    """Everything that stops this message from going out now. Empty means it may.

    `newest` is the date of the newest IRS files here, if there are any.
    """
    reasons = []
    if not store.is_approved(draft):
        reasons.append("You haven't approved this exact text and address.")
    if earlier := store.sent(draft.key):
        reasons.append(
            f"The connection broke while sending it on {long_date(earlier.started_at)}, so it "
            "may have gone out. Look in your Sent folder."
            if earlier.state == "started"
            else f"It went out on {long_date(earlier.started_at)}."
        )
    if why := store.why_never(draft.organization_key, draft.address):
        reasons.append(f"This organization or address must be left alone: {why}.")
    if draft.is_answer:
        reply = store.reply(draft.reply_number)
        if reply is None or reply.from_address != draft.address.lower():
            reasons.append("An answer can only go to the address that wrote to us.")
        return reasons

    if store.has_answered(draft.organization_key):
        reasons.append("They've answered, so no more outreach.")
    if draft.is_reminder:
        reasons += _reminder(draft, store, today)
    if draft.due <= today:
        reasons.append(f"Its first deadline has passed. {_WRITE_AGAIN}")
    reasons += _out_of_date(draft, store, today, newest)
    if draft.organization_key.startswith("group:"):
        reasons += trial.reasons_to_wait(draft, store, today)
    if problem := too_many_bounces(store):
        reasons.append(problem)
    return reasons


def _reminder(draft: Draft, store: Store, today: dt.date) -> list[str]:
    first = store.sent(draft.organization_key)
    if first is None or first.state != "sent":
        return ["The first message hasn't gone out, as far as we know."]
    if today - first.started_at.date() < BEFORE_A_REMINDER:
        return [f"It's less than {BEFORE_A_REMINDER.days} days since the first message."]
    return []


def due_a_reminder(store: Store, today: dt.date) -> dict[str, dt.date]:
    """Organizations that haven't answered their first message, and the day it went out."""
    return {
        send.organization: send.started_at.date()
        for send in store.sends()
        if send.state == "sent"
        and today - send.started_at.date() >= BEFORE_A_REMINDER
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
    sent = sum(send.state != "refused" for send in store.sends())
    bounced = sum(reply.kind is Kind.BOUNCED and not reply.done for reply in store.replies())
    if bounced >= 3 and bounced * 20 > sent:
        return f"{bounced} of {sent} messages didn't arrive. Look at those first."
    return ""


class Outlook(NamedTuple):
    ready: list[Draft]
    by_hand: list[Draft]
    """Ready too, but for a web form, which only the owner can fill in."""
    waiting: list[tuple[Draft, list[str]]]


def outlook(store: Store, today: dt.date, newest: dt.date | None) -> Outlook:
    """Sort the approved drafts that haven't gone out by whether they may go now."""
    result = Outlook([], [], [])
    for draft in store.approved():
        sent = store.sent(draft.key)
        if sent and sent.state == "sent":
            continue
        if reasons := reasons_to_wait(draft, store, today, newest):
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

    Each message is checked again just before it goes. The intention to send is saved first, so if
    the connection breaks at the wrong moment, nothing is ever sent a second time by itself. If
    the server refuses us, and not just one address, the run stops.
    """
    check_ready(settings, sender)
    already = sum(
        send.method == "email" and send.state != "refused" and send.started_at.date() == today
        for send in store.sends()
    )
    room = max(0, settings.daily_limit - already)
    count = 0
    for draft in drafts:
        if count == room:
            say(f"That's {settings.daily_limit} today, the daily limit.")
            break
        if count:
            pause(_GAP)
        if draft.channel != "email" or reasons_to_wait(draft, store, today, newest):
            continue
        message_id = mail.new_message_id(settings)
        email = mail.compose(draft, sender, settings, message_id, _answers(draft, store))
        store.start_send(draft, message_id)
        try:
            mailer.send(email)
        except RefusedError as error:
            store.finish_send(message_id, "refused", str(error))
            if not error.about_address:
                raise
            if error.bad_address:
                store.never_contact("", draft.address, f"the mail server refused it: {error}")
            say(f"Refused: {draft.organization}. {error}")
            continue
        _finish(store, draft, message_id)
        count += 1
        say(f"Sent: {draft.organization}")
    return count


def check_ready(settings: Settings, sender: Sender) -> None:
    """Refuse to send at all unless the owner has turned it on, under an honest name."""
    if not settings.enabled:
        raise mail.MailError("sending is off. docs/sending.md explains how to turn it on")
    mail.check_identity(sender, settings)


def _finish(store: Store, draft: Draft, message_id: str) -> None:
    store.finish_send(message_id, "sent")
    if draft.is_answer:
        store.finish_reply(draft.reply_number)


def record_by_hand(store: Store, draft: Draft, today: dt.date, newest: dt.date | None) -> list[str]:
    """Note that the owner sent an approved message themselves, such as through a web form.

    The same rules apply. Returns the reasons it shouldn't go out, if there are any.
    """
    reasons = reasons_to_wait(draft, store, today, newest)
    if not reasons:
        message_id = f"<by-hand.{draft.fingerprint[:32]}@localhost>"
        store.start_send(draft, message_id, method="by hand")
        _finish(store, draft, message_id)
    return reasons


def settle_unknown(store: Store, draft: Draft, went_out: bool) -> None:
    """Record what the owner found out about a message that was cut off while sending."""
    send = store.sent(draft.key)
    if send and send.state == "started":
        store.finish_send(
            send.message_id, "sent" if went_out else "refused", "settled by the owner"
        )


def _answers(draft: Draft, store: Store) -> str:
    """The Message-ID of the reply an answer belongs to, so mail programs thread them."""
    reply = store.reply(draft.reply_number) if draft.is_answer else None
    return reply.message_id if reply else ""
