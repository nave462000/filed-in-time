"""When a message may go out, and that it never goes out twice."""

from __future__ import annotations

import datetime as dt
import sqlite3
from collections.abc import Iterator
from email.message import EmailMessage
from pathlib import Path

import pytest
from made_up import DECEMBER_2023, MAY, chapter, write_irs_files
from test_mail import SENDER, SETTINGS
from test_messages import at_risk, parent
from test_store import DRAFT

from filed_in_time import messages, sending
from filed_in_time.deadlines import Month
from filed_in_time.mail import MailError, RefusedError
from filed_in_time.messages import Message
from filed_in_time.risk import Status
from filed_in_time.store import (
    REMINDER,
    ApprovalError,
    Draft,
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
ONE, TWO = Subject("000000001", DECEMBER_2023), Subject("000000002", DECEMBER_2023)
READY = DRAFT._replace(subjects=(ONE, TWO))
STILL = Standing(Status.AT_RISK, DECEMBER_2023, NEWEST)


class Outbox:
    """A mail server that keeps what it's given, or fails in a chosen way."""

    def __init__(self, *errors: Exception | None) -> None:
        self.emails: list[EmailMessage] = []
        self._errors = list(errors)

    def send(self, email: EmailMessage) -> None:
        error = self._errors.pop(0) if self._errors else None
        if error:
            raise error
        self.emails.append(email)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    with open_store(tmp_path) as opened:
        add(opened, READY)
        opened.save_standings({ONE.ein: STILL, TWO.ein: STILL})
        yield opened


def add(store: Store, *drafts: Draft) -> None:
    store.save(drafts)
    for draft in drafts:
        store.approve(draft.key, draft.fingerprint)


def send(store: Store, outbox: Outbox, today: dt.date = TODAY, **settings: object) -> int:
    chosen = SETTINGS._replace(**settings)  # type: ignore[arg-type]
    drafts = store.approved()
    return sending.send_all(
        store, outbox, drafts, SENDER, chosen, today, NEWEST, lambda text: None, lambda gap: None
    )


def why(
    store: Store, draft: Draft = READY, today: dt.date = TODAY, newest: dt.date = NEWEST
) -> str:
    return " ".join(sending.reasons_to_wait(draft, store, today, newest))


def reply(store: Store, kind: Kind, number: int = 1, organization: str = READY.key) -> int:
    when = dt.datetime(2027, 1, 6, tzinfo=dt.UTC)
    assert store.save_reply(f"<{number}@x>", organization, "a@b.example", when, "", "", kind)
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
        store.never_contact(other.key, other.address, "they asked us to stop")

    sending.send_all(
        store, outbox, [READY, other], SENDER, SETTINGS, TODAY, NEWEST,
        lambda text: None, someone_asks_during_the_pause,
    )  # fmt: skip
    assert gaps == [30]
    assert [email["To"] for email in outbox.emails] == [READY.address]


def test_nothing_goes_out_while_sending_is_off(store: Store) -> None:
    outbox = Outbox()
    with pytest.raises(MailError, match="sending is off"):
        send(store, outbox, enabled=False)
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
    store.start_send(READY, "<1@x>")
    with pytest.raises(sqlite3.IntegrityError):
        store.start_send(READY, "<2@x>")


def test_a_bad_address_is_never_tried_again(store: Store) -> None:
    add(store, READY._replace(key="parent:0043"))
    outbox = Outbox(RefusedError(550, "no such user", about_address=True))
    assert send(store, outbox) == 0, "the second draft is for the same address"
    assert "must be left alone: the mail server refused it" in why(store)


def test_a_temporary_refusal_can_be_tried_again(store: Store) -> None:
    assert send(store, Outbox(RefusedError(450, "busy", about_address=True))) == 0
    assert send(store, Outbox()) == 1


def test_if_the_server_refuses_us_the_run_stops(store: Store) -> None:
    add(store, READY._replace(key="parent:0043", address="other@chess.example"))
    outbox = Outbox(RefusedError(554, "quota", about_address=False))
    with pytest.raises(RefusedError):
        send(store, outbox)
    assert outbox.emails == []
    assert why(store) == "", "it didn't go out, and the address isn't to blame"


def test_an_opt_out_is_for_good(store: Store) -> None:
    store.never_contact(READY.key, "someone@else.example", "asked us to stop")
    assert "asked us to stop" in why(store)
    assert "asked us to stop" in why(store, READY._replace(key=READY.key + REMINDER))


def test_an_opt_out_covers_the_address_wherever_it_is_used(store: Store) -> None:
    store.never_contact("parent:9999", READY.address.upper(), "asked us to stop")
    assert "asked us to stop" in why(store)


def test_an_answer_ends_the_outreach(store: Store) -> None:
    reply(store, Kind.QUESTION)
    assert "They've answered" in why(store)


def test_an_automatic_reply_does_not_count_as_an_answer(store: Store) -> None:
    reply(store, Kind.AUTOMATIC)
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
        three = READY._replace(subjects=(ONE, TWO, Subject("000000003", DECEMBER_2023)))
        store.save([three], replace=True)
        store.approve(three.key, three.fingerprint)
        assert "1 of its 3 groups have filed or left" in why(store, three)


def test_waits_for_fresh_irs_files(store: Store) -> None:
    assert "Run: filed-in-time fetch" in why(store, today=dt.date(2027, 2, 1))
    reasons = sending.reasons_to_wait(READY, store, TODAY, None)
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
    assert sending.due_a_reminder(store, DAY_21) == {READY.key: TODAY}
    reply(store, Kind.AUTOMATIC)
    assert sending.due_a_reminder(store, dt.date.max), "an absence note isn't an answer"
    reply(store, Kind.WILL_FILE, 2)
    assert sending.due_a_reminder(store, dt.date.max) == {}


def test_no_reminder_after_a_request_to_stop_or_an_earlier_reminder(store: Store) -> None:
    other = READY._replace(key="parent:0043", address="other@chess.example")
    add(store, other)
    for draft in (READY, other):
        store.start_send(draft, f"<{draft.key}@x>")
        store.finish_send(f"<{draft.key}@x>", "sent")
    assert len(sending.due_a_reminder(store, dt.date.max)) == 2
    store.never_contact(READY.key, READY.address, "they asked us to stop")
    store.start_send(other._replace(key=other.key + REMINDER), "<r@x>")
    assert sending.due_a_reminder(store, dt.date.max) == {}


# Answers, which go only to someone who wrote to us


def answer_to(store: Store, address: str = "a@b.example") -> Draft:
    number = reply(store, Kind.QUESTION)
    draft = READY._replace(key=f"answer:{READY.key}:{number}", address=address, subjects=())
    add(store, draft)
    return draft


def test_an_answer_goes_out_in_the_same_thread(store: Store) -> None:
    draft = answer_to(store)
    assert why(store, draft, today=MAY) == "", "neither the deadline nor old files hold it back"
    outbox = Outbox()
    assert send(store, outbox) == 1, "the first message no longer goes, as they've answered"
    (email,) = outbox.emails
    assert (email["To"], email["In-Reply-To"]) == ("a@b.example", "<1@x>")
    (sent,) = store.sends()
    assert sent.organization == READY.key, "so a reply to it is matched too"
    assert store.replies()[0].done


def test_an_answer_goes_only_to_the_address_that_wrote(store: Store) -> None:
    draft = answer_to(store, address="someone@else.example")
    assert "only go to the address that wrote to us" in why(store, draft)
    stray = READY._replace(key=f"answer:{READY.key}:99", address="a@b.example")
    add(store, stray)
    assert "only go to the address that wrote to us" in why(store, stray)


def test_no_answer_to_an_organization_that_asked_us_to_stop(store: Store) -> None:
    draft = answer_to(store)
    store.never_contact(READY.key, "colleague@chess.example", "they asked us to stop")
    assert "they asked us to stop" in why(store, draft)


# When something goes wrong


def test_the_owner_settles_whether_a_cut_off_message_went_out(store: Store) -> None:
    store.start_send(READY, "<1@x>")
    sending.settle_unknown(store, READY, went_out=False)
    assert why(store) == "", "it can be sent again"
    store.start_send(READY, "<2@x>")
    sending.settle_unknown(store, READY, went_out=True)
    assert "It went out on" in why(store)
    sending.settle_unknown(store, READY, went_out=False)
    assert "It went out on" in why(store), "settled once, for good"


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
        "UPDATE do_not_contact SET address = 'x'",
        "DELETE FROM do_not_contact",
    ],
)
def test_the_record_of_what_was_sent_cannot_be_rewritten(store: Store, change: str) -> None:
    store.start_send(READY, "<1@x>")
    store.finish_send("<1@x>", "sent")
    store.never_contact(READY.key, READY.address, "they asked us to stop")
    with pytest.raises(sqlite3.IntegrityError):
        store._connection.execute(change)


def test_stops_everything_when_too_many_bounce(store: Store) -> None:
    for number in range(40):
        store.start_send(READY._replace(key=f"parent:1{number:03d}"), f"<{number}@x>")
        store.finish_send(f"<{number}@x>", "sent")
    bounces = [reply(store, Kind.BOUNCED, n, f"parent:1{n:03d}") for n in range(2)]
    assert why(store) == ""
    bounces.append(reply(store, Kind.BOUNCED, 3, "parent:1003"))
    assert "3 of 40 messages didn't arrive" in why(store)
    store.finish_reply(bounces[0])
    assert why(store) == "", "the owner has looked at one"


def test_keeps_to_the_daily_limit_across_runs(store: Store) -> None:
    others = [
        READY._replace(key=f"parent:1{n:03d}", address=f"desk{n}@chess.example") for n in range(4)
    ]
    add(store, *others)
    outbox, chosen = Outbox(), SETTINGS._replace(daily_limit=2)
    tomorrow = TODAY + dt.timedelta(days=1)
    for day, expected in ((TODAY, 2), (TODAY, 0), (tomorrow, 2)):
        sent = sending.send_all(
            store, outbox, others, SENDER, chosen, day, NEWEST, lambda text: None, lambda gap: None
        )
        assert sent == expected


def test_a_web_form_is_left_to_the_owner(store: Store) -> None:
    form = READY._replace(
        key="parent:0043", channel="web form", address="https://chess.example/contact"
    )
    add(store, form)
    outbox = Outbox()
    assert send(store, outbox) == 1
    outlook = sending.outlook(store, TODAY, NEWEST)
    assert outlook.by_hand == [form]
    assert sending.record_by_hand(store, form, TODAY, NEWEST) == []
    assert "It went out on" in why(store, form)


def test_sending_by_hand_follows_the_same_rules(store: Store) -> None:
    store.never_contact(READY.key, READY.address, "asked us to stop")
    assert sending.record_by_hand(store, READY, TODAY, NEWEST)
    assert store.sends() == []


def test_looks_groups_up_in_the_newest_files(tmp_path: Path) -> None:
    write_irs_files(
        tmp_path,
        now=[chapter(1), chapter(2), chapter(3, last_return=Month(2025, 12))],
        last_filed={1: DECEMBER_2023, 2: Month(2025, 12), 3: DECEMBER_2023, 9: DECEMBER_2023},
    )
    three = Subject("000000003", DECEMBER_2023)
    with open_store(tmp_path) as store:
        store.save([READY._replace(subjects=(ONE, TWO, three))])
        assert sending.refresh_standings(tmp_path, store) == NEWEST
        standings = store.standings()
    assert standings == {
        ONE.ein: STILL,
        TWO.ein: STILL._replace(last_filed=Month(2025, 12)),
        three.ein: STILL._replace(status=Status.FILED_SINCE),
    }


def test_a_drafted_message_records_who_it_is_about() -> None:
    family = parent(at_risk(1), at_risk(2))
    assert {chapter.group.ein for chapter in family.at_risk} == {ONE.ein, TWO.ein}
    assert messages.problems(READY.message, READY.as_of) == []
