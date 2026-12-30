"""When a message may go out, and that it never goes out twice."""

from __future__ import annotations

import datetime as dt
import shutil
import sqlite3
from collections.abc import Iterable, Iterator, Mapping
from email import message_from_bytes
from email.message import EmailMessage
from email.policy import default
from pathlib import Path
from typing import Any

import pytest
from conftest import SENT_AT
from fake_claude import ANSWER
from made_up import DECEMBER_2023, MAY, chapter, group, head_office, write_irs_files, write_lists
from test_mail import SENDER, SETTINGS
from test_messages import at_risk, parent, write_to_office
from test_research import TARGET
from test_store import DRAFT, ask_to_stop, bounce_back

from filed_in_time import irs, mail, messages, screening, sending, sources
from filed_in_time.deadlines import Month
from filed_in_time.irs import Group
from filed_in_time.mail import MailError, RefusedError, Settings
from filed_in_time.messages import Message
from filed_in_time.risk import Status
from filed_in_time.store import (
    REMINDER,
    ApprovalError,
    Draft,
    HandCheck,
    Kind,
    Standing,
    Store,
    Subject,
    open_store,
)

pytestmark = pytest.mark.usefixtures("clock")

TODAY = dt.date(2027, 1, 5)
DAY_20, DAY_21 = (TODAY + dt.timedelta(days=days) for days in (20, 21))
NEWEST = dt.date(2026, 12, 7)
ONE, TWO = (Subject(f"00000000{number}", DECEMBER_2023, MAY) for number in (1, 2))
READY = DRAFT._replace(subjects=(ONE, TWO))
STILL = Standing(Status.AT_RISK, DECEMBER_2023, NEWEST)


class Outbox:
    """A mail server that keeps what it's given, or fails in a chosen way."""

    def __init__(self, *errors: Exception | None) -> None:
        self.emails: list[EmailMessage] = []
        self._errors = list(errors)

    def send(self, address: str, email: bytes) -> None:
        error = self._errors.pop(0) if self._errors else None
        if error:
            raise error
        message = message_from_bytes(email, policy=default)
        assert message["To"] == address
        self.emails.append(message)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    with open_store(tmp_path) as opened:
        add(opened, READY)
        opened.save_standings({ONE.ein: STILL, TWO.ein: STILL})
        yield opened


def add(store: Store, *drafts: Draft) -> None:
    store.save(drafts)
    store.save_screening({draft.organization_key: "" for draft in drafts}, TODAY)
    for draft in drafts:
        store.approve(draft.key, draft.fingerprint)


def send(store: Store, outbox: Outbox, today: dt.date = TODAY, **settings: object) -> int:
    chosen = SETTINGS._replace(**settings)  # type: ignore[arg-type]
    drafts = store.approved()
    return sending.send_all(
        store, outbox, drafts, SENDER, chosen, today, look_up, lambda text: None, lambda gap: None
    )


def look_up() -> dt.date:
    """The tests say for themselves how everyone stands."""
    return NEWEST


def why(
    store: Store, draft: Draft = READY, today: dt.date = TODAY, newest: dt.date = NEWEST
) -> str:
    return " ".join(sending.reasons_to_wait(draft, store, today, newest, SENDER))


def reply(
    store: Store, kind: Kind, number: int = 1, organization: str = READY.key, done: bool = False
) -> int:
    when = dt.datetime(2027, 1, 6, tzinfo=dt.UTC)
    assert store.save_reply(f"<{number}@x>", organization, "a@b.example", when, "", "", kind, done)
    return max(saved.id for saved in store.replies())


def test_an_approved_message_goes_to_its_address_once(store: Store) -> None:
    outbox = Outbox()
    assert send(store, outbox) == 1
    (email,) = outbox.emails
    assert email["To"] == READY.address
    assert send(store, outbox) == 0
    assert len(outbox.emails) == 1


def test_a_request_to_stop_counts_until_the_last_moment(store: Store) -> None:
    other = READY._replace(key="parent:0043", address="other@chess.example")
    add(store, other)
    outbox, gaps = Outbox(), []

    def someone_asks_during_the_pause(gap: float) -> None:
        gaps.append(gap)
        ask_to_stop(store, other.key)

    sending.send_all(
        store, outbox, [READY, other], SENDER, SETTINGS, TODAY, look_up,
        lambda text: None, someone_asks_during_the_pause,
    )  # fmt: skip
    assert gaps == [30]
    assert [email["To"] for email in outbox.emails] == [READY.address]


@pytest.mark.parametrize("off", [False, None, "false", "true", 1])
def test_nothing_goes_out_unless_sending_is_plainly_on(store: Store, off: object) -> None:
    outbox = Outbox()
    with pytest.raises(MailError, match="sending is off"):
        send(store, outbox, enabled=off)
    assert outbox.emails == []


def test_nothing_goes_out_from_an_address_that_looks_official(store: Store) -> None:
    outbox = Outbox()
    with pytest.raises(MailError, match="government"):
        send(store, outbox, from_address="notice@irs.example")
    assert outbox.emails == []


def test_a_message_changed_after_approval_waits(store: Store) -> None:
    store.edit(READY.key, READY.address, READY.message._replace(subject="Changed"))
    changed = store.draft(READY.key)
    assert changed
    assert "haven't approved" in why(store, changed)
    assert "haven't approved" in why(store), "nor can an old copy of it be sent"
    assert send(store, Outbox()) == 0


def test_if_the_connection_breaks_it_is_never_sent_again(store: Store) -> None:
    with pytest.raises(ConnectionError):
        send(store, Outbox(ConnectionError("gone")))
    assert "may have gone out" in why(store)
    outbox = Outbox()
    assert send(store, outbox) == 0
    assert outbox.emails == []


def test_the_database_itself_refuses_a_second_send(store: Store) -> None:
    assert store.start_send(READY, "<1@x>")
    assert not store.start_send(READY, "<2@x>")
    assert [send.message_id for send in store.sends()] == ["<1@x>"]


def test_two_runs_at_once_send_one_copy(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    """The other run gets there between this one's last check and its own record."""
    outbox = Outbox()
    new_id = mail.new_message_id

    def meanwhile(settings: Settings) -> str:
        store.start_send(READY, "<other-run@x>")
        return new_id(settings)

    monkeypatch.setattr(mail, "new_message_id", meanwhile)
    assert send(store, outbox) == 0
    assert outbox.emails == []


def test_a_bad_address_is_not_tried_again(store: Store) -> None:
    add(store, READY._replace(key="parent:0043"))
    outbox = Outbox(RefusedError("550 5.1.1 no such user"))
    assert send(store, outbox) == 0, "the second draft is for the same address"
    assert "must be left alone: mail to it doesn't arrive" in why(store)
    (refusal,) = store.replies()
    assert (refusal.failed_address, refusal.body) == (READY.address, "550 5.1.1 no such user")
    store.sort_reply(refusal, Kind.AUTOMATIC)
    store.finish_reply(refusal.id)
    assert why(store) == "", "the owner knows better"


def test_a_server_that_turns_everyone_down_is_stopped(store: Store) -> None:
    others = [
        READY._replace(key=f"parent:1{n:03d}", address=f"desk{n}@chess.example") for n in range(5)
    ]
    add(store, *others)
    outbox = Outbox(*[RefusedError("550 5.1.1 no such user")] * 6)
    assert send(store, outbox) == 0
    assert len(store.sends()) == 3
    assert "3 of 3 messages didn't arrive" in why(store)


@pytest.mark.parametrize("said", ["553 5.7.1 Sender address rejected", "450 4.2.1 Busy"])
def test_if_the_server_refuses_us_the_run_stops_and_blames_no_one(store: Store, said: str) -> None:
    other = READY._replace(key="parent:0043", address="other@chess.example")
    add(store, other)
    outbox = Outbox(RefusedError(said))
    with pytest.raises(RefusedError):
        send(store, outbox)
    assert outbox.emails == []
    assert why(store) == why(store, other) == "", "both can go once the problem is fixed"
    ready = sending.outlook(store, TODAY, NEWEST, SENDER).ready
    assert [draft.key for draft in ready] == [other.key, READY.key], "the refused one goes last"


def test_a_request_to_stop_covers_the_reminder_too(store: Store) -> None:
    ask_to_stop(store, READY.key)
    assert "asked us to stop. If that's a mistake, correct it on the Replies page." in why(store)
    assert "asked us to stop" in why(store, READY._replace(key=READY.key + REMINDER))


def test_a_request_to_stop_covers_the_address_wherever_it_is_used(store: Store) -> None:
    same_desk = READY._replace(key="parent:0043", address=READY.address.upper())
    store.start_send(same_desk, "<1@x>")
    ask_to_stop(store, same_desk.key)
    assert "asked us to stop" in why(store)


def test_an_answer_ends_the_outreach(store: Store) -> None:
    reply(store, Kind.QUESTION)
    assert "They've been in touch" in why(store)


def shares_the_address(store: Store) -> Draft:
    """A message about another group, to the same person. The first one has gone out."""
    store.start_send(READY, "<1@x>")
    store.finish_send("<1@x>", "sent")
    other = READY._replace(key="parent:0043", address=READY.address.title())
    add(store, other)
    assert why(store, other) == ""
    return other


def test_nothing_goes_to_an_address_while_an_email_about_it_is_unread(store: Store) -> None:
    other = shares_the_address(store)
    number = reply(store, Kind.UNSORTED)
    assert "unread email from this address, or about it" in why(store, other)
    store.finish_reply(number)
    assert why(store, other) == "", "it was about the first group alone"
    when = dt.datetime(2027, 1, 7, tzinfo=dt.UTC)
    store.save_reply("<2@x>", "parent:9999", READY.address, when, "", "Hi", Kind.UNSORTED)
    assert "unread email from this address, or about it" in why(store, other)


def test_nobody_hears_twice_who_was_unhappy_the_first_time(store: Store) -> None:
    other = shares_the_address(store)
    reply(store, Kind.UPSET, done=True)
    assert "they were unhappy to hear from us" in why(store, other)
    assert "unhappy" not in why(store, answer_to(store, number=2)), "but the owner can answer"


def test_what_looks_automatic_counts_until_the_owner_has_read_it(store: Store) -> None:
    """Help desks and mailing tools put the same label on what people write."""
    number = reply(store, Kind.AUTOMATIC)
    assert "They've been in touch" in why(store)
    store.finish_reply(number)
    assert why(store) == ""


def test_an_email_nobody_has_matched_holds_everything_back(store: Store) -> None:
    number = reply(store, Kind.UNSORTED, organization="")
    assert "isn't matched to anyone" in why(store)
    assert send(store, Outbox()) == 0
    store.finish_reply(number)
    assert why(store) == ""


@pytest.mark.parametrize(
    "standing",
    [
        None,
        STILL._replace(status=Status.FILED_SINCE),
        STILL._replace(status=Status.NOT_ACTIVE),
        STILL._replace(last_filed=Month(2026, 12)),
        STILL._replace(as_of=NEWEST - dt.timedelta(days=30)),
    ],
)
def test_waits_if_any_group_in_it_has_filed_or_gone(
    store: Store, standing: Standing | None
) -> None:
    if standing:
        store.save_standings({TWO.ein: standing})
        assert "1 of its 2 groups have filed or left" in why(store)
        assert "--draft --replace" in why(store)
    else:
        three = READY._replace(subjects=(ONE, TWO, Subject("000000003", DECEMBER_2023, MAY)))
        store.save([three], replace=True)
        store.approve(three.key, three.fingerprint)
        assert "1 of its 3 groups have filed or left" in why(store, three)


def test_waits_for_fresh_irs_files(store: Store) -> None:
    assert "Run: filed-in-time fetch" in why(store, today=dt.date(2027, 2, 1))
    reasons = sending.reasons_to_wait(READY, store, TODAY, None, SENDER)
    assert reasons == [
        "No IRS files here, so someone may have filed since. Run: filed-in-time fetch"
    ]


def test_a_single_group_that_has_filed_needs_no_new_draft(store: Store) -> None:
    single = READY._replace(key="parent:0043", subjects=(ONE,))
    add(store, single)
    store.save_standings({ONE.ein: STILL._replace(status=Status.FILED_SINCE)})
    assert "so it doesn't need this" in why(store, single)


def test_too_late_is_too_late(store: Store) -> None:
    assert "deadline has passed" in why(store, today=MAY)


def test_a_message_must_not_give_old_facts(store: Store) -> None:
    newest = NEWEST + dt.timedelta(days=46)
    store.save_standings({ein: STILL._replace(as_of=newest) for ein in (ONE.ein, TWO.ein)})
    assert "It gives IRS files from December 7, 2026" in why(store, READY, newest, newest)


def test_one_reminder_after_three_weeks_and_no_more(store: Store) -> None:
    later = dt.date(2027, 1, 11)
    fresh_text = READY.message.body.replace("December 7, 2026", "January 11, 2027")
    reminder = READY._replace(
        key=READY.key + REMINDER, message=Message("Reminder", fresh_text), as_of=later
    )
    add(store, reminder)
    assert "first message hasn't gone out" in why(store, reminder)
    store.start_send(READY, "<1@x>")
    assert "first message hasn't gone out" in why(store, reminder), "it was cut off"
    store.finish_send("<1@x>", "sent")
    assert "less than 21 days" in why(store, reminder, DAY_20, DAY_20 - dt.timedelta(days=30))
    fresh = {ONE.ein: STILL._replace(as_of=DAY_20), TWO.ein: STILL._replace(as_of=DAY_20)}
    store.save_standings(fresh)
    assert why(store, reminder, DAY_21, DAY_20) == ""
    store.start_send(reminder, "<2@x>")
    store.finish_send("<2@x>", "sent")
    assert "It went out on January 5, 2027." in why(store, reminder, DAY_21, DAY_20)


def test_knows_who_is_due_a_reminder(store: Store) -> None:
    assert sending.due_a_reminder(store, dt.date.max) == {}
    store.start_send(READY, "<1@x>")
    assert sending.due_a_reminder(store, dt.date.max) == {}, "it may not have gone out"
    store.finish_send("<1@x>", "sent")
    assert sending.due_a_reminder(store, DAY_20) == {}
    (due,) = sending.due_a_reminder(store, DAY_21).values()
    assert (due.organization, due.day, due.address) == (READY.key, TODAY, READY.address)
    reply(store, Kind.AUTOMATIC, done=True)
    assert sending.due_a_reminder(store, dt.date.max), "the owner saw it was an absence note"
    reply(store, Kind.WILL_FILE, 2)
    assert sending.due_a_reminder(store, dt.date.max) == {}


def test_no_reminder_after_a_stop_a_failed_delivery_or_a_reminder(store: Store) -> None:
    other = READY._replace(key="parent:0043", address="other@chess.example")
    gone = READY._replace(key="parent:0044", address="gone@chess.example")
    add(store, other, gone)
    for draft in (READY, other, gone):
        store.start_send(draft, f"<{draft.key}@x>")
        store.finish_send(f"<{draft.key}@x>", "sent")
    assert len(sending.due_a_reminder(store, dt.date.max)) == 3
    bounce_back(store, gone.key, gone.address)
    assert gone.key not in sending.due_a_reminder(store, dt.date.max)
    ask_to_stop(store, READY.key)
    store.start_send(other._replace(key=other.key + REMINDER), "<r@x>")
    assert sending.due_a_reminder(store, dt.date.max) == {}


# Answers, which go only to someone who wrote to us


def answer_to(store: Store, address: str = "a@b.example", number: int = 1) -> Draft:
    number = reply(store, Kind.QUESTION, number)
    draft = READY._replace(key=f"answer:{READY.key}:{number}", address=address, subjects=())
    add(store, draft)
    return draft


def test_an_answer_goes_out_in_the_same_thread(store: Store) -> None:
    draft = answer_to(store)
    assert why(store, draft, today=MAY) == "", "neither the deadline nor old files hold it back"
    made_up = READY._replace(key=f"answer:{READY.key}:{reply(store, Kind.OTHER, 2)}")
    store._connection.execute("UPDATE replies SET message_id = '<abc@localhost>' WHERE id = 2")
    assert sending._answers(made_up, store) == "", "an ID we made up would mean nothing to them"
    outbox = Outbox()
    assert send(store, outbox) == 1, "the first message no longer goes, as they've answered"
    (email,) = outbox.emails
    assert (email["To"], email["In-Reply-To"]) == ("a@b.example", "<1@x>")
    (sent,) = store.sends()
    assert sent.organization == READY.key, "so a reply to it is matched too"
    answered = store.reply(draft.reply_number)
    assert answered
    assert answered.done


def test_an_answer_goes_only_to_the_address_that_wrote(store: Store) -> None:
    draft = answer_to(store, address="someone@else.example")
    assert "only go to the address that wrote to us" in why(store, draft)
    stray = READY._replace(key=f"answer:{READY.key}:99", address="a@b.example")
    add(store, stray)
    assert "only go to the address that wrote to us" in why(store, stray)


def test_no_reminder_to_someone_we_have_answered(store: Store) -> None:
    """Their help desk had labelled their question as automatic, and nobody changed that."""
    store.start_send(READY, "<1@x>")
    store.finish_send("<1@x>", "sent")
    draft = answer_to(store)
    question = store.reply(draft.reply_number)
    assert question
    store.sort_reply(question, Kind.AUTOMATIC)
    assert send(store, Outbox()) == 1
    assert sending.due_a_reminder(store, dt.date.max) == {}


def test_someone_can_be_answered_at_an_address_that_failed_before(store: Store) -> None:
    draft = answer_to(store)
    bounce_back(store, READY.key, draft.address)
    assert why(store, draft) == ""


def test_an_answer_waits_if_the_email_was_about_someone_else(store: Store) -> None:
    draft = answer_to(store)
    store.place_reply(draft.reply_number, "parent:0043", done=False)
    assert "about someone else" in why(store, draft)


def test_no_answer_to_an_organization_that_asked_us_to_stop(store: Store) -> None:
    draft = answer_to(store)
    ask_to_stop(store, READY.key, "colleague@chess.example")
    assert "they asked us to stop" in why(store, draft)


# When something goes wrong


def test_nobody_is_asked_about_a_message_that_may_still_be_on_its_way(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    in_nine_minutes = dt.datetime.fromisoformat(SENT_AT) + dt.timedelta(minutes=9)
    monkeypatch.setattr("filed_in_time.sending._now", lambda: in_nine_minutes)
    store.start_send(READY, "<1@x>")
    sending.settle_unknown(store, READY, went_out=False)
    sent = store.sent(READY.key)
    assert sent
    assert sent.state == "started"


def test_the_owner_settles_whether_a_cut_off_message_went_out(store: Store) -> None:
    store.start_send(READY, "<1@x>")
    sending.settle_unknown(store, READY, went_out=False)
    assert why(store) == "", "it can be sent again"
    store.start_send(READY, "<2@x>")
    sending.settle_unknown(store, READY, went_out=True)
    assert "It went out on" in why(store)
    sending.settle_unknown(store, READY, went_out=False)
    assert "It went out on" in why(store), "settled once, for good"


def test_a_copy_in_the_mailbox_proves_the_owner_wrong(store: Store) -> None:
    store.start_send(READY, "<1@x>")
    sending.settle_unknown(store, READY, went_out=False)
    store.found_copy("<1@x>")
    assert "It went out on" in why(store)
    assert send(store, Outbox()) == 0


def test_finding_a_copy_never_gets_in_the_way(store: Store) -> None:
    """Another command may find it while the mail server is still answering, or much later."""
    store.start_send(READY, "<1@x>")
    store.found_copy("<1@x>")
    store.finish_send("<1@x>", "refused", "too late")
    assert [send.state for send in store.sends()] == ["sent"]
    other = READY._replace(key="parent:0043")
    store.start_send(other, "<2@x>")
    store.finish_send("<2@x>", "refused")
    store.start_send(other, "<3@x>")
    store.found_copy("<2@x>")
    assert [send.state for send in store.sends()] == ["sent", "refused", "started"]


def test_what_was_sent_is_kept_as_it_was(store: Store) -> None:
    store.start_send(READY, "<1@x>")
    with pytest.raises(ApprovalError, match="kept as it was"):
        store.edit(READY.key, READY.address, Message("Other", "words"))
    assert store.save([READY._replace(organization="Other")], replace=True) == 1
    assert store.draft(READY.key) == READY
    for change in ("UPDATE drafts SET body = 'x'", "DELETE FROM drafts"):
        with pytest.raises(sqlite3.IntegrityError, match="kept as it was"):
            store._connection.execute(change)


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE sends SET address = 'x'",
        "DELETE FROM sends",
        "UPDATE sends SET state = 'refused' WHERE state = 'sent'",
        "UPDATE sends SET state = 'started' WHERE state = 'refused'",
    ],
)
def test_the_record_of_what_was_sent_cannot_be_rewritten(store: Store, change: str) -> None:
    store.start_send(READY, "<1@x>")
    store.finish_send("<1@x>", "sent")
    store.start_send(READY._replace(key="parent:0043"), "<2@x>")
    store.finish_send("<2@x>", "refused")
    with pytest.raises(sqlite3.IntegrityError):
        store._connection.execute(change)


def test_stops_everything_when_too_many_bounce(store: Store) -> None:
    for number in range(40):
        address = f"desk{number}@league.example"
        store.start_send(
            READY._replace(key=f"parent:1{number:03d}", address=address), f"<{number}@x>"
        )
        store.finish_send(f"<{number}@x>", "sent")
    bounces = [reply(store, Kind.BOUNCED, n, f"parent:1{n:03d}") for n in range(2)]
    assert why(store) == ""
    bounces.append(reply(store, Kind.BOUNCED, 3, "parent:1003"))
    assert "3 of 40 messages didn't arrive" in why(store)
    store.finish_reply(bounces[0])
    assert why(store) == "", "the owner has looked at one"


def test_two_runs_at_once_keep_to_one_daily_limit(store: Store) -> None:
    for number in range(4):
        draft = READY._replace(key=f"parent:1{number:03d}")
        assert store.start_send(draft, f"<{number}@x>", limit=3) is (number < 3)


def test_one_message_that_cannot_be_made_does_not_stop_the_others(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = READY._replace(key="parent:0043", address="other@chess.example")
    add(store, other)
    compose = mail.compose

    def picky(draft: Draft, *others: Any) -> EmailMessage:
        if draft.key == READY.key:
            raise ValueError("bad character")
        return compose(draft, *others)

    monkeypatch.setattr(mail, "compose", picky)
    outbox = Outbox()
    assert send(store, outbox) == 1
    assert [email["To"] for email in outbox.emails] == [other.address]
    assert store.sent(READY.key) is None


def test_waits_for_the_owners_own_signature(store: Store) -> None:
    unsigned = READY._replace(
        key="parent:0043",
        message=READY.message._replace(body=READY.message.body.replace(SENDER.name, "A friend")),
    )
    add(store, unsigned)
    assert "isn't signed" in why(store, unsigned)


def test_a_reminder_goes_only_where_the_first_message_went(store: Store) -> None:
    store.start_send(READY, "<1@x>")
    store.finish_send("<1@x>", "sent")
    elsewhere = READY._replace(key=READY.key + REMINDER, address="other@chess.example")
    add(store, elsewhere)
    assert f"goes where the first message went: {READY.address}" in why(store, elsewhere, DAY_21)


def test_keeps_to_the_daily_limit_across_runs(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    others = [
        READY._replace(key=f"parent:1{n:03d}", address=f"desk{n}@chess.example") for n in range(4)
    ]
    add(store, *others)
    outbox, chosen = Outbox(), SETTINGS._replace(daily_limit=2)
    tomorrow = "2027-01-06T17:00:00+00:00"
    for day, now, expected in (
        (TODAY, SENT_AT, 2),
        (TODAY, SENT_AT, 0),
        (TODAY + dt.timedelta(days=1), tomorrow, 2),
    ):
        monkeypatch.setattr("filed_in_time.store._now", lambda now=now: now)
        sent = sending.send_all(
            store, outbox, others, SENDER, chosen, day, look_up, lambda text: None, lambda gap: None
        )
        assert sent == expected


def test_a_web_form_is_left_to_the_owner(store: Store) -> None:
    form = READY._replace(
        key="parent:0043", channel="web form", address="https://chess.example/contact"
    )
    add(store, form)
    outbox = Outbox()
    assert send(store, outbox) == 1
    outlook = sending.outlook(store, TODAY, NEWEST, SENDER)
    assert outlook.by_hand == [form]
    assert sending.record_by_hand(store, form)
    assert "It went out on" in why(store, form)


def test_what_the_owner_sent_themselves_is_on_record_whatever_has_come_up(store: Store) -> None:
    unapproved = READY._replace(key="parent:0043")
    store.save([unapproved])
    assert not sending.record_by_hand(store, unapproved)
    ask_to_stop(store, READY.key)
    assert sending.record_by_hand(store, READY)
    assert "It went out on" in why(store), "so it can't go out again"
    assert not sending.record_by_hand(store, READY)


def test_looks_groups_up_in_the_newest_files(tmp_path: Path) -> None:
    write_irs_files(
        tmp_path,
        now=[chapter(1), chapter(2), chapter(3, last_return=Month(2025, 12))],
        last_filed={1: DECEMBER_2023, 2: Month(2025, 12), 3: DECEMBER_2023, 9: DECEMBER_2023},
    )
    three, gone = (Subject(f"00000000{number}", DECEMBER_2023, MAY) for number in (3, 4))
    with open_store(tmp_path) as store:
        store.save([READY._replace(subjects=(ONE, TWO, three, gone))])
        assert sending.refresh_standings(tmp_path, store) == NEWEST
        standings = store.standings()
    usual = STILL._replace(files=standings[ONE.ein].files)
    assert standings == {
        ONE.ein: usual,
        TWO.ein: usual._replace(last_filed=Month(2025, 12)),
        three.ein: usual._replace(status=Status.FILED_SINCE),
        gone.ein: usual._replace(status=Status.MISSING, last_filed=None),
    }


JUNE, NOVEMBER = Month(2024, 6), dt.date(2027, 11, 15)


@pytest.mark.parametrize(
    ("due", "said"),
    [
        (MAY, ""),
        (NOVEMBER, "Its deadline has changed since this was written. Write it again"),
        (None, "An older version wrote it, and its deadlines may be wrong. Write it again"),
    ],
)
def test_a_message_waits_if_its_deadline_has_changed(
    tmp_path: Path, due: dt.date | None, said: str
) -> None:
    """A group can change its tax year, and a rule can be corrected."""
    now = [group(1, last_return=JUNE, tax_year_ends_in=12), group(2)]
    write_irs_files(tmp_path, now=now, last_filed={1: JUNE, 2: DECEMBER_2023})
    old = TARGET._replace(last_filed=JUNE, due=NOVEMBER)
    draft = READY._replace(key=f"group:{TARGET.ein}", subjects=(Subject(TARGET.ein, JUNE, due),))
    with open_store(tmp_path) as store:
        for number, target in enumerate((old, TARGET._replace(ein="000000002"))):
            store.save_site(target, number, "a contact to check", ANSWER, {})
        store.save([draft])
        sending.refresh_standings(tmp_path, store)
        assert [finding.target.due for finding in store.findings()] == [MAY, MAY]
        reasons = why(store, store.drafts()[0])
        assert said in reasons
        assert ("deadline" in reasons) is bool(said)


def test_an_email_to_a_parent_waits_if_an_older_version_wrote_any_of_it(store: Store) -> None:
    for subjects, waits in (((ONE, TWO), False), ((ONE, TWO._replace(due=None)), True)):
        reasons = why(store, READY._replace(subjects=subjects))
        assert ("An older version wrote it" in reasons) is waits


def test_an_email_to_a_parent_waits_if_one_of_its_deadlines_has_changed(tmp_path: Path) -> None:
    """Whatever the owner has made of its text. That's no place to look for a date."""
    now = [
        head_office(9),
        chapter(1, last_return=JUNE, tax_year_ends_in=12),
        chapter(2, tax_year_ends_in=6),  # May is still the earlier day.
    ]
    write_irs_files(tmp_path, now=now, last_filed={1: JUNE, 2: DECEMBER_2023})
    changed = "The deadline of 1 of them has changed since this was written."
    with open_store(tmp_path) as store:
        for due, waits in ((NOVEMBER, True), (MAY, False)):
            store.save([READY._replace(subjects=(Subject(ONE.ein, JUNE, due), TWO))], replace=True)
            store.edit(READY.key, READY.address, Message("In my own words", "No dates at all"))
            sending.refresh_standings(tmp_path, store)
            assert (changed in why(store, store.drafts()[0])) is waits


def test_a_group_that_has_filed_needs_no_new_message(tmp_path: Path) -> None:
    """Its next deadline is years away. But writing again would cancel approvals of others."""
    write_irs_files(tmp_path, now=[group(1)], last_filed={1: Month(2025, 12)})
    draft = READY._replace(key=f"group:{TARGET.ein}", subjects=(ONE,))
    with open_store(tmp_path) as store:
        store.save_site(TARGET, 1, "a contact to check", ANSWER, {"claims": [], "contact": ""})
        store.save([draft])
        sending.refresh_standings(tmp_path, store)
        assert store.deadline(f"group:{TARGET.ein}") == dt.date(2029, 5, 15)
        assert "so it doesn't need this" in why(store, draft)
        assert "Write it again" not in why(store, draft)


def test_looks_again_after_every_fetch_and_every_update_of_the_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A list can change twice in a day, and a rule can be corrected."""
    write_irs_files(tmp_path, now=[chapter(1)], last_filed={1: DECEMBER_2023})
    looked = 0
    read_groups = irs.read_groups

    def count(paths: Iterable[Path]) -> Iterator[Group]:
        nonlocal looked
        looked += 1
        return read_groups(paths)

    monkeypatch.setattr(irs, "read_groups", count)
    with open_store(tmp_path) as store:
        store.save([READY._replace(subjects=(ONE,))])
        for _ in range(2):
            sending.refresh_standings(tmp_path, store)
        assert looked == 1
        sources.latest(sources.SANCTIONED, tmp_path).path.touch()
        for _ in range(2):
            sending.refresh_standings(tmp_path, store)
        assert looked == 2
        monkeypatch.setattr(sending, "_program", lambda: "another one")
        sending.refresh_standings(tmp_path, store)
        assert looked == 3


def test_the_mark_of_the_program_changes_with_its_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sending, "__file__", str(tmp_path / "sending.py"))
    marks = set()
    for code in ("one = 1", "one = 2"):
        (tmp_path / "risk.py").write_text(code)
        sending._program.cache_clear()
        marks.add(sending._program())
    sending._program.cache_clear()
    assert len(marks) == 2


@pytest.mark.parametrize("failure", ["a list can't be read", "someone presses Ctrl-C"])
def test_a_look_up_that_breaks_off_starts_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """Otherwise the next run would think that everyone has been looked up."""
    write_irs_files(tmp_path, now=[head_office(9), chapter(1)], last_filed={1: DECEMBER_2023})
    draft = READY._replace(subjects=(ONE,))
    with open_store(tmp_path) as store:
        add(store, draft)
        sending.refresh_standings(tmp_path, store)
        assert why(store, draft) == ""
        write_lists(tmp_path, barred={9: "Cease and Desist Order"}, published="2027-01-04")
        sanctions = sources.latest(sources.SANCTIONED, tmp_path).path
        rows = sanctions.read_text()
        with monkeypatch.context() as broken:
            if "Ctrl-C" in failure:
                broken.setattr(Store, "save_screening", raise_interrupt)
            else:
                sanctions.write_text("something,else\n")
            for _ in range(2):
                with pytest.raises((KeyboardInterrupt, irs.FormatError)):
                    sending.refresh_standings(tmp_path, store)
        sanctions.write_text(rows)
        sending.refresh_standings(tmp_path, store)
        assert "Attorney General has ordered it to stop" in why(store, draft)


def test_an_outdated_look_up_never_replaces_a_newer_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The review page may still be reading the old files when `send` is done with the new ones."""
    write_irs_files(tmp_path, now=[head_office(9), chapter(1)], last_filed={1: DECEMBER_2023})
    read_groups, save = irs.read_groups, Store.save_screening
    saved = []

    def meanwhile(paths: Iterable[Path]) -> Iterator[Group]:
        monkeypatch.setattr(irs, "read_groups", read_groups)
        write_lists(tmp_path, barred={9: "Cease and Desist Order"}, published="2027-01-04")
        with open_store(tmp_path) as another_window:
            sending.refresh_standings(tmp_path, another_window)
        return read_groups(paths)

    def note(store: Store, left_out: Mapping[str, str], checked: dt.date) -> None:
        saved.append(bool(left_out[READY.organization_key]))
        save(store, left_out, checked)

    monkeypatch.setattr(irs, "read_groups", meanwhile)
    monkeypatch.setattr(Store, "save_screening", note)
    draft = READY._replace(subjects=(ONE,))
    with open_store(tmp_path) as store:
        store.save([draft])
        assert sending.refresh_standings(tmp_path, store) == dt.date(2026, 12, 7)
        assert saved == [True]
        assert "has ordered it to stop" in why(store, draft)


def test_a_list_that_comes_in_during_a_run_counts_from_the_next_message_on(tmp_path: Path) -> None:
    offices = [head_office(9), head_office(8, parent="0043")]
    write_irs_files(tmp_path, now=[*offices, chapter(1)], last_filed={1: DECEMBER_2023})
    first = READY._replace(subjects=(ONE,))
    second = first._replace(key="parent:0043", address="other@chess.example")
    outbox = Outbox()

    def a_list_comes_in(gap: float) -> None:
        write_lists(tmp_path, barred={8: "Revoked"}, published="2027-01-04")

    with open_store(tmp_path) as store:
        add(store, first, second)
        sent = sending.send_all(
            store, outbox, [first, second], SENDER, SETTINGS, TODAY,
            lambda: sending.refresh_standings(tmp_path, store), lambda text: None, a_list_comes_in,
        )  # fmt: skip
    assert sent == 1
    assert [email["To"] for email in outbox.emails] == [first.address]


def raise_interrupt(*args: object) -> None:
    raise KeyboardInterrupt


@pytest.mark.parametrize("changed", [("2026-12-07", "2027-01-08"), ("2027-01-11", "2026-12-24")])
def test_looks_again_when_either_irs_file_has_changed(
    tmp_path: Path, changed: tuple[str, str]
) -> None:
    write_irs_files(tmp_path, now=[chapter(1)], last_filed={1: DECEMBER_2023})
    with open_store(tmp_path) as store:
        store.save([READY._replace(subjects=(ONE,))])
        sending.refresh_standings(tmp_path, store)
        write_irs_files(
            tmp_path, now=[chapter(1)], last_filed={1: Month(2026, 12)}, published=changed
        )
        sending.refresh_standings(tmp_path, store)
        assert store.standings()[ONE.ein].last_filed == Month(2026, 12)


def test_a_drafted_message_records_who_it_is_about() -> None:
    family = parent(at_risk(1), at_risk(2))
    assert {chapter.group.ein for chapter in family.at_risk} == {ONE.ein, TWO.ein}
    assert messages.problems(READY.message, READY.as_of) == []


def test_a_single_group_waits_until_a_person_has_confirmed_its_contact(store: Store) -> None:
    """Even if its draft was approved, and even if the check has been taken back since."""
    store.save_sample([TARGET])
    store.save_finding(TARGET, ANSWER, {"claims": [], "contact": ""})
    draft = READY._replace(key=f"group:{TARGET.ein}")
    unconfirmed = "haven't confirmed its contact"
    assert unconfirmed in why(store, draft)
    for verdict, left_out, waits in (
        ("yes", False, False),
        ("unsure", False, True),
        ("yes", True, True),
    ):
        store.save_hand_check(TARGET.ein, HandCheck("yes", verdict, "", TODAY, left_out))
        assert (unconfirmed in why(store, draft)) is waits
        assert (unconfirmed in why(store, draft._replace(key=draft.key + REMINDER))) is waits
    assert unconfirmed not in why(store), "a parent organization has no such check"


def test_nothing_goes_to_anyone_an_authority_has_acted_against_since(tmp_path: Path) -> None:
    """They weren't on any list yet when their message was approved."""
    about = (Subject(TARGET.ein, DECEMBER_2023, MAY),)
    single = DRAFT._replace(key=f"group:{TARGET.ein}", subjects=about)
    to_office = DRAFT._replace(key="parent:0042", subjects=about)
    left_out = "left out, because California's Attorney General has suspended or revoked its"
    write_irs_files(
        tmp_path,
        now=[group(1), chapter(4), head_office(5)],
        last_filed={1: DECEMBER_2023},
    )

    def screened(store: Store, barred: dict[int, str], day: str) -> tuple[bool, bool]:
        write_lists(tmp_path, barred, published=day)
        sending.refresh_standings(tmp_path, store)
        reminder = single._replace(key=single.key + REMINDER)
        assert (left_out in why(store, single)) is (left_out in why(store, reminder))
        return left_out in why(store, single), left_out in why(store, to_office)

    with open_store(tmp_path) as store:
        store.save([single])
        assert screened(store, {}, "2026-12-25") == (False, False)
        store.save([to_office])
        assert "against recent lists" in why(store, to_office)
        assert screened(store, {}, "2026-12-25") == (False, False)
        assert "against recent lists" not in why(store, to_office), "a new draft is looked up"
        only_members = {1: "Suspended", 4: "Suspended"}
        assert screened(store, only_members, "2026-12-26") == (True, False), "the office may know"
        assert screened(store, {5: "Revoked"}, "2026-12-27") == (False, True)
        assert screened(store, {}, "2026-12-28") == (False, False), "it was cleared"


def test_a_message_that_names_a_barred_chapter_has_to_be_written_again(tmp_path: Path) -> None:
    """We help nobody whom an authority has acted against, through their head office either."""
    draft = READY._replace(subjects=(ONE, TWO))
    filed = {1: DECEMBER_2023, 2: DECEMBER_2023}
    write_irs_files(tmp_path, now=[head_office(9), chapter(1), chapter(2)], last_filed=filed)
    with open_store(tmp_path) as store:
        add(store, draft)
        sending.refresh_standings(tmp_path, store)
        assert why(store, draft) == ""
        write_lists(tmp_path, barred={2: "Revoked"}, published="2027-01-04")
        sending.refresh_standings(tmp_path, store)
        assert "Left out by now: 1 of its 2 groups." in why(store, draft)
        reminder = draft._replace(key=draft.key + REMINDER)
        assert "Left out by now: 1 of its 2 groups." in why(store, reminder)


def test_the_owners_own_list_counts_as_soon_as_it_changes(tmp_path: Path) -> None:
    write_irs_files(tmp_path, now=[head_office(9), chapter(1)], last_filed={1: DECEMBER_2023})
    draft = READY._replace(subjects=(ONE,))
    with open_store(tmp_path) as store:
        add(store, draft)
        sending.refresh_standings(tmp_path, store)
        for listed, waits in (("000000009", True), ("000000008", False)):
            screening.own_list(tmp_path).write_text(listed)
            sending.refresh_standings(tmp_path, store)
            assert ("it's on the owner's own list" in why(store, draft)) is waits


def test_nothing_goes_to_a_head_office_that_cannot_be_looked_up(tmp_path: Path) -> None:
    """If it isn't on the IRS's list, it may have lost its own status."""
    draft = READY._replace(subjects=(ONE,))
    gone = "its head office isn't on the IRS's list of active nonprofits"
    with open_store(tmp_path) as store:
        store.save([draft])
        for now, is_gone in (([chapter(1)], True), ([head_office(9), chapter(1)], False)):
            write_irs_files(tmp_path, now=now, last_filed={1: DECEMBER_2023})
            store.save_standings({ONE.ein: STILL})  # So it looks again, though no date changed.
            sending.refresh_standings(tmp_path, store)
            assert (gone in why(store, draft)) is is_gone


@pytest.mark.parametrize(
    ("last_return", "epostcard", "said"),
    [
        (Month(2023, 8), None, "The head office may lose its own status on January 15, 2027"),
        (DECEMBER_2023, None, "The head office may lose its own status on May 17, 2027"),
        (Month(2022, 8), None, "The head office's own deadline was January 15, 2026."),
        (Month(2024, 6), None, ""),  # It has until November, and its chapters only until May.
        (Month(2025, 8), None, ""),
        (Month(2023, 8), Month(2025, 8), ""),  # The list doesn't show that one yet.
    ],
)
def test_an_email_about_chapters_waits_if_their_head_office_comes_first(
    tmp_path: Path, last_return: Month, epostcard: Month | None, said: str
) -> None:
    office = head_office(9, last_return=last_return)
    filed = {1: DECEMBER_2023} | ({9: epostcard} if epostcard else {})
    write_irs_files(tmp_path, now=[office, chapter(1)], last_filed=filed)
    about_chapters = READY._replace(subjects=(ONE,))
    about_itself = about_chapters._replace(
        subjects=(Subject(office.ein, last_return, MAY),), message=write_to_office()
    )
    with open_store(tmp_path) as store:
        add(store, about_chapters)
        sending.refresh_standings(tmp_path, store)
        reasons = why(store, about_chapters)
        assert said in reasons
        assert ("head office" in reasons) is bool(said)
        assert "The head office" not in why(store, about_itself)


@pytest.mark.parametrize(
    ("offices", "waits"),
    [
        ([head_office(9, last_return=Month(2023, 9))], True),  # In February, between the two.
        ([head_office(9, last_return=Month(2023, 9), filing_code="06")], False),  # A church.
        ([head_office(n, last_return=Month(2023, m)) for n, m in ((7, 12), (8, 9), (9, 12))], True),
    ],
)
def test_a_head_office_comes_first_if_any_chapter_is_due_after_it(
    tmp_path: Path, offices: list[Group], waits: bool
) -> None:
    august = Subject("000000001", Month(2023, 8), dt.date(2027, 1, 15))
    now = [*offices, chapter(1, last_return=august.last_filed), chapter(2)]
    write_irs_files(tmp_path, now=now, last_filed={1: august.last_filed, 2: DECEMBER_2023})
    draft = READY._replace(subjects=(august, TWO))
    with open_store(tmp_path) as store:
        add(store, draft)
        sending.refresh_standings(tmp_path, store)
        assert ("its own status on February 16, 2027" in why(store, draft)) is waits


@pytest.mark.parametrize(
    "later",
    [
        head_office(9, last_return=Month(2025, 8)),
        head_office(9, last_return=Month(2023, 8), filing_code="06"),  # It never had to file.
    ],
)
def test_an_email_about_chapters_can_go_out_once_their_head_office_is_safe(
    tmp_path: Path, later: Group
) -> None:
    with open_store(tmp_path) as store:
        add(store, READY._replace(subjects=(ONE,)))
        for office, waits in ((head_office(9, last_return=Month(2023, 8)), True), (later, False)):
            write_irs_files(tmp_path, now=[office, chapter(1)], last_filed={1: DECEMBER_2023})
            store.save_standings({ONE.ein: STILL})  # So it looks again, though no date changed.
            sending.refresh_standings(tmp_path, store)
            assert ("The head office may lose its own status" in why(store)) is waits


def test_a_head_office_that_has_closed_gets_no_email_about_its_chapters(tmp_path: Path) -> None:
    now = [head_office(9), chapter(1)]
    write_irs_files(
        tmp_path, now=now, last_filed={1: DECEMBER_2023, 9: Month(2025, 12)}, closed=[9]
    )
    with open_store(tmp_path) as store:
        add(store, READY._replace(subjects=(ONE,)))
        sending.refresh_standings(tmp_path, store)
        assert "its head office has told the IRS that it has closed" in why(store)


def test_an_email_to_a_head_office_waits_if_its_deadline_has_changed(tmp_path: Path) -> None:
    """Now it's due on February 16, by the month its tax year ends in."""
    september, january = Month(2023, 9), dt.date(2027, 1, 15)
    office = head_office(9, last_return=september)
    write_irs_files(tmp_path, now=[office, chapter(1)])
    changed = "Its deadline has changed since this was written. Write it again with --draft"
    with open_store(tmp_path) as store:
        for due, waits in ((january, True), (dt.date(2027, 2, 16), False)):
            about = (Subject(office.ein, september, due),)
            store.save([READY._replace(subjects=about, message=write_to_office())], replace=True)
            sending.refresh_standings(tmp_path, store)
            assert (changed in why(store, store.drafts()[0])) is waits


def test_an_email_to_a_head_office_has_its_own_last_days(store: Store) -> None:
    """Writing it again wouldn't help. And the IRS changes what its system takes each December."""
    draft = READY._replace(message=write_to_office(), due=dt.date(2028, 1, 18))
    for today, passed, outdated in (
        (dt.date(2027, 11, 30), False, False),
        (dt.date(2027, 12, 1), False, True),
        (dt.date(2028, 1, 18), True, True),
    ):
        reasons = why(store, draft, today)
        assert ("Its deadline has passed." in reasons) is passed
        assert ("Its advice is out of date by now" in reasons) is outdated
        assert "deadline has passed. Write it again" not in reasons


def test_says_how_to_write_a_reminder_again(store: Store) -> None:
    late = MAY + dt.timedelta(days=1)
    assert "deadline has passed. Write it again with --draft --replace." in why(store, READY, late)
    reminder = READY._replace(key=READY.key + REMINDER)
    assert "passed. Write it again with --remind --replace." in why(store, reminder, late)


def test_a_head_office_that_has_sent_an_e_postcard_since_hears_nothing_more(tmp_path: Path) -> None:
    """Most of them file a longer form. A small one doesn't have to."""
    office = head_office(9, last_return=Month(2023, 8))
    draft = READY._replace(
        subjects=(Subject(office.ein, Month(2023, 8), dt.date(2027, 1, 15)),),
        message=write_to_office(),
    )
    with open_store(tmp_path) as store:
        add(store, draft)
        for filed, waits in (({}, False), ({9: Month(2025, 8)}, True)):
            write_irs_files(tmp_path, now=[office, chapter(1)], last_filed=filed)
            store.save_standings({ONE.ein: STILL, office.ein: STILL})  # So it looks again.
            sending.refresh_standings(tmp_path, store)
            assert ("The head office has filed or left the IRS list" in why(store, draft)) is waits


@pytest.mark.parametrize("about_the_office", [False, True])
def test_nothing_goes_out_unless_the_lists_are_recent(
    tmp_path: Path, about_the_office: bool
) -> None:
    """The state may not have changed its list for months. What counts is when we last looked."""
    old = "hasn't been checked against recent lists"
    office = head_office(9, last_return=Month(2023, 8) if about_the_office else Month(2025, 12))
    write_irs_files(tmp_path, now=[office, chapter(1)], last_filed={1: DECEMBER_2023})
    with open_store(tmp_path) as store:
        message = write_to_office() if about_the_office else READY.message
        store.save([READY._replace(subjects=(ONE,), message=message)])
        assert old in why(store), "it was never looked up"
        for checked, waits in (("2026-11-20", True), ("2026-11-21", False)):
            write_lists(tmp_path, {}, published="2026-06-01", checked=checked)
            for later in Path(tmp_path / "lists").glob("*/2026-12-16"):
                shutil.rmtree(later)
            sending.refresh_standings(tmp_path, store)
            assert (old in why(store)) is waits
