"""What happens to an email someone sends back. It can say anything, so nothing in it is trusted."""

from __future__ import annotations

import datetime as dt
import re
import time
from collections.abc import Iterator
from email.message import EmailMessage
from pathlib import Path

import anthropic
import httpx2
import pytest
from fake_claude import FakeClaude, final, message
from test_mail import SENDER, SETTINGS
from test_messages import write, write_to_office
from test_store import DRAFT

from filed_in_time import answers, mail, messages, replies
from filed_in_time.answers import GAP
from filed_in_time.mail import Arrived
from filed_in_time.store import REMINDER, Kind, SavedReply, Store, open_store
from filed_in_time.survey import BudgetError

SENT = "<1.2.filed-in-time@project.example>"
OURS = DRAFT.message.body
QUOTED = "\n".join(f"> {line}" for line in OURS.splitlines())


def email(text: str = "", html: str = "", **headers: str) -> bytes:
    made = EmailMessage()
    usual = {
        "From": "Robin Example <robin@chess.example>",
        "Subject": f"Re: {DRAFT.message.subject}",
        "Date": "Wed, 06 Jan 2027 09:30:00 -0800",
        "Message-ID": "<reply-1@chess.example>",
        "In-Reply-To": SENT,
    }
    for name, value in (usual | {k.replace("_", "-"): v for k, v in headers.items()}).items():
        if value:
            made[name] = value
    if text or not html:
        made.set_content(text)
    if html:
        made.set_content(html, subtype="html")
    return made.as_bytes()


def bounce(action: str = "failed", address: str = DRAFT.address) -> bytes:
    return f"""From: Mail Delivery Subsystem <mailer-daemon@mail.example>
To: hello@project.example
Subject: Delivery Status Notification
Message-ID: <{action}@mail.example>
Auto-Submitted: auto-replied
Content-Type: multipart/report; report-type=delivery-status; boundary="b"

--b
Content-Type: text/plain

Your message wasn't delivered. To unsubscribe from these notices, reply STOP.
--b
Content-Type: message/delivery-status

Reporting-MTA: dns; mail.example

Final-Recipient: rfc822; {address}
Action: {action}
Status: 5.1.1

--b--
""".encode()


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    with open_store(tmp_path) as opened:
        opened.save([DRAFT])
        opened.start_send(DRAFT, SENT)
        opened.finish_send(SENT, "sent")
        yield opened


def collect(store: Store, *emails: bytes) -> dict[str, int]:
    mailbox = [Arrived("INBOX", "1", number, raw) for number, raw in enumerate(emails, 1)]
    return dict(replies.collect(store, mailbox, SETTINGS))


def only(store: Store) -> SavedReply:
    (reply,) = store.replies()
    return reply


# Finding out who it's from


def test_keeps_a_reply_with_the_organization_it_belongs_to(store: Store) -> None:
    assert collect(store, email("What does it cost?")) == {Kind.UNSORTED: 1}
    reply = only(store)
    assert reply.organization == DRAFT.key
    assert reply.from_address == "robin@chess.example", "it was passed on to someone else"
    assert reply.received_at == dt.datetime(2027, 1, 6, 17, 30, tzinfo=dt.UTC)
    assert reply.body == "What does it cost?"
    assert store.has_answered(DRAFT.key)


def test_reading_the_mailbox_again_adds_nothing(store: Store) -> None:
    collect(store, email("Hi"))
    assert collect(store, email("Hi")) == {}
    assert len(store.replies()) == 1
    for _ in range(2):
        collect(store, bounce())
    assert len(store.replies()) == 2


def test_knows_an_address_we_wrote_to_even_without_the_thread(store: Store) -> None:
    raw = email("New thread", From=DRAFT.address.upper(), In_Reply_To="", Subject="Question")
    assert collect(store, raw) == {Kind.UNSORTED: 1}
    assert only(store).organization == DRAFT.key


def test_knows_our_subject_when_nothing_else_is_left(store: Store) -> None:
    """A provider can replace our Message-ID, and a colleague can answer from their own address."""
    longer = DRAFT._replace(
        key="parent:0043",
        address="other@chess.example",
        message=DRAFT.message._replace(subject=f"Royal {DRAFT.message.subject}"),
    )
    store.save([longer])
    store.start_send(longer, "<9.filed-in-time@project.example>")
    for number, subject in enumerate((DRAFT.message.subject, longer.message.subject)):
        raw = email(
            "stop",
            From=f"colleague{number}@elsewhere.example",
            In_Reply_To="<replaced@provider.example>",
            Subject=f"[External] RE: {subject}",
            Message_ID=f"<{number}@elsewhere.example>",
        )
        assert collect(store, raw) == {Kind.STOP: 1}
    assert sorted(reply.organization for reply in store.replies()) == [DRAFT.key, longer.key]


def test_keeps_mail_it_cannot_match_for_the_owner_to_look_at(store: Store) -> None:
    stray = email(
        "Buy now",
        From="shop@shop.example",
        In_Reply_To="<other@shop.example>",
        Subject="Keep your tax-exempt status with our service",
    )
    assert collect(store, stray) == {replies.NOT_MATCHED: 1}
    assert only(store).organization == ""
    assert store.unplaced() == 1
    replies.place(store, only(store), "")
    assert store.unplaced() == 0, "the owner said it's about nobody we wrote to"


def test_our_own_copies_are_not_replies(store: Store) -> None:
    """Some providers replace our Message-ID, and some the address we send from."""
    us = {"From": SETTINGS.from_address, "To": DRAFT.address, "In_Reply_To": ""}
    us["Subject"] = DRAFT.message.subject
    as_sent = email(OURS, Message_ID=SENT, **us)
    other_id = email(OURS, Message_ID="<new@provider.example>", **us)
    other_sender = email(OURS, Message_ID=SENT, **(us | {"From": "pat@provider.example"}))
    with_a_footer = email(f"{OURS}\nSent with ExampleMail", Message_ID=SENT, **us)
    assert collect(store, as_sent, other_id, other_sender, with_a_footer) == {}
    assert store.replies() == []


def test_a_copy_with_another_id_still_shows_that_a_message_went_out(store: Store) -> None:
    other = DRAFT._replace(key="parent:0043", address="other@library.example")
    store.save([other])
    store.start_send(other, "<9.filed-in-time@project.example>")
    headers = {"From": SETTINGS.from_address, "Subject": DRAFT.message.subject}
    replaced = {"Message_ID": "<new@provider.example>", "In_Reply_To": ""}
    collect(store, email(OURS, To=other.address, **headers, **replaced))
    assert [send.state for send in store.sends()] == ["sent", "sent"]


def test_our_text_sent_back_to_us_is_a_reply(store: Store) -> None:
    same_subject = {"Subject": DRAFT.message.subject, "To": SETTINGS.from_address}
    assert collect(store, email(OURS, **same_subject)) == {Kind.UNSORTED: 1}
    passed_on = same_subject | {"To": DRAFT.address, "Message_ID": "<3@x.example>"}
    assert collect(store, email(OURS, **passed_on)) == {Kind.UNSORTED: 1}, "or passed on"
    assert collect(store, email("Please stop", Message_ID=SENT)) == {Kind.STOP: 1}, "not our words"
    group = {"From": f"'Robin' via Hello <{SETTINGS.from_address}>", "Message_ID": "<2@x.example>"}
    assert collect(store, email(OURS, Subject="Unsubscribe", **group)) == {Kind.STOP: 1}


def twin(store: Store) -> str:
    """A second group with the same name, so the same subject line."""
    other = DRAFT._replace(key="parent:0043", address="other@library.example")
    store.save([other])
    store.start_send(other, "<9.filed-in-time@project.example>")
    return other.key


LOST_ID = {"In_Reply_To": "<replaced@provider.example>"}


def test_groups_with_the_same_name_do_not_get_each_others_replies(store: Store) -> None:
    other = twin(store)
    raw = email("We've filed", From="other@library.example", **LOST_ID)
    assert collect(store, raw) == {Kind.UNSORTED: 1}
    assert only(store).organization == other
    from_neither = email("Is this real?", Message_ID="<2@x.example>", **LOST_ID)
    assert collect(store, from_neither) == {replies.NOT_MATCHED: 1}
    narrow = QUOTED.replace('"stop"', '\n> "stop"\n>')
    quoted = email(f"Is it real?\n\n{narrow}", Message_ID="<3@x.example>", **LOST_ID)
    assert collect(store, quoted) == {replies.NOT_MATCHED: 1}
    assert Kind.STOP not in {reply.kind for reply in store.replies()}, "that was our own text"


def test_when_the_subject_and_the_sender_disagree_the_owner_decides(store: Store) -> None:
    other = DRAFT._replace(
        key="parent:0043",
        address="other@library.example",
        message=DRAFT.message._replace(subject="Another subject"),
    )
    store.save([other])
    store.start_send(other, "<9.filed-in-time@project.example>")
    raw = email("Hello", From=other.address, **LOST_ID)
    assert collect(store, raw) == {replies.NOT_MATCHED: 1}


def test_goes_by_the_message_they_pressed_reply_on(store: Store) -> None:
    other = twin(store)
    second = "<9.filed-in-time@project.example>"
    raw = f"References: {SENT} {second}\n".encode() + email("Hi", In_Reply_To=second)
    collect(store, raw)
    assert only(store).organization == other


def test_a_mail_server_is_nobody_we_know(store: Store) -> None:
    """All of a provider's failure notices come from one address."""
    collect(store, bounce())
    vague = email("It failed", From="mailer-daemon@mail.example", In_Reply_To="", Subject="Failure")
    assert collect(store, vague) == {replies.NOT_MATCHED: 1}


def test_an_email_set_aside_by_mistake_can_be_taken_back(store: Store) -> None:
    raw = email("Leave us out of this", In_Reply_To="", Subject="Hi", From="b@board.example")
    collect(store, raw)
    replies.place(store, only(store), "")
    assert not store.has_answered(DRAFT.key)
    replies.place(store, only(store), DRAFT.key)
    assert store.has_answered(DRAFT.key)
    assert not only(store).done, "so it's back among the ones to read"


# Requests to stop


@pytest.mark.parametrize(
    "text",
    [
        "stop",
        "STOP.",
        "Stop please",
        "Please stop!",
        "Unsubscribe",
        "Remove me",
        "No thanks",
        "Please take us off your list.",
        "Hello, please don\N{RIGHT SINGLE QUOTATION MARK}t contact us again. Thanks, Robin",
        "Quit emailing this address",
        "Please don't send us any more emails",
        "Please do not send any more of these",
        "No more emails please",
        "Do not contact this address again",
        "Please do not contact our organization again",
        "Take our name off your list",
        "Please take my email off your mailing list",
        "Delete us from your list",
        "Please delete my email address",
        "Leave us alone",
        "We are not interested",
        "We don't want to receive these emails",
        "I do not wish to receive further messages",
        "Hello. Please stop this. Robin",
        "Stop spamming us",
        "Remove clubs@chess.example from your list",
        "Do not email again",
        "Please discontinue these emails",
        "Please cease all contact",
        "Hello, how can I unsubscribe from this? Robin",
        "We'd like to opt out of this, please.",
        "Our board met and would like you to stop\ncontacting us about this. Thank you.",
        "Our secretary retired in 2024, so please take us\noff your list.",
        f"stop\n\nOn Tue, Jan 5, 2027 at 9 AM Pat <hello@project.example>\nwrote:\n{QUOTED}",
        f"{QUOTED}\n\nstop",
        f"Stop\n\nFrom: Pat Example\nSent: Tuesday, January 5, 2027\nTo: Robin\n\n{OURS}",
    ],
)
def test_a_request_to_stop_takes_effect_at_once(store: Store, text: str) -> None:
    assert collect(store, email(text)) == {Kind.STOP: 1}
    assert store.why_never(DRAFT.key, "anyone@else.example") == "they asked us to stop"
    assert store.why_never("parent:9999", "robin@chess.example"), "the person who asked, too"


def test_a_shared_address_that_hides_who_wrote_hides_no_request_to_stop(store: Store) -> None:
    """A Google Group can put our own address in place of the sender's."""
    group = f"'Robin' via Hello <{SETTINGS.from_address}>"
    assert collect(store, email("Please stop writing to us.", From=group)) == {Kind.STOP: 1}
    assert store.why_never(DRAFT.key, "") == "they asked us to stop"
    assert only(store).from_address == "", "we don't know who it was"
    new = {"In_Reply_To": "", "Subject": "Hello", "Message_ID": "<2@x.example>"}
    assert collect(store, email("Stop", From=group, **new)) == {replies.NOT_MATCHED: 1}


def test_a_second_email_with_the_same_id_is_read_too(store: Store) -> None:
    collect(store, email("Thanks, got it"))
    assert collect(store, email("Please stop")) == {Kind.STOP: 1}
    assert store.why_never(DRAFT.key, "") == "they asked us to stop"


@pytest.mark.parametrize(
    ("text", "nothing_else"),
    [
        ("stop", True),
        ("Unsubscribe, please.", True),
        (f"STOP\n\n{QUOTED}", True),
        ("", True),
        ("Please stop writing to us. We closed in 2024.", False),
        ("Which form do we need?\n\nRobin\n\nChess League, 1 Example Street\nUnsubscribe", False),
        ("Which form is it?\n\nPlease do not email us Social Security numbers.", False),
    ],
)
def test_the_owner_reads_every_request_to_stop_that_says_more(
    store: Store, text: str, nothing_else: bool
) -> None:
    raw = email(text, Subject="stop") if not text else email(text)
    assert collect(store, raw) == {Kind.STOP: 1}
    assert store.why_never(DRAFT.key, "")
    assert only(store).done is nothing_else


def test_the_owner_can_correct_what_only_looks_like_a_request_to_stop(store: Store) -> None:
    collect(store, email("Which form do we need?\n\nRobin\n\n--\nUnsubscribe"))
    assert store.why_never(DRAFT.key, "") == "they asked us to stop", "to be on the safe side"
    answer = replies.settle(store, only(store), Kind.QUESTION, ["how"], False, SENDER)
    assert answer
    assert store.why_never(DRAFT.key, answer.address) == ""
    assert store.has_answered(DRAFT.key), "outreach is over either way"


def test_claude_can_never_undo_a_request_to_stop(store: Store) -> None:
    collect(store, email("What does it cost?"))
    as_claude_saw_it = only(store)
    replies.settle(store, as_claude_saw_it, Kind.STOP, [], False, SENDER)
    late = replies.settle(store, as_claude_saw_it, Kind.QUESTION, ["cost"], False, SENDER)
    assert late is None, "the owner was faster"
    assert store.why_never(DRAFT.key, "") == "they asked us to stop"
    assert not sort(store).requests, "and it isn't asked about one that's known"


PARAGRAPHS = OURS.split("\n\n")
OPT_OUT_LINE = next(line for line in OURS.splitlines() if "stop" in line)


@pytest.mark.parametrize(
    "body",
    [
        f"-----Original Message-----\nFrom: Pat\n\n{OURS}\n\nSTOP",
        f"From: Pat\nSent: Tuesday\nTo: Robin\n\n{OURS}\n\nplease stop writing to us",
        OURS.replace(OPT_OUT_LINE, f"{OPT_OUT_LINE}\nstop"),
        "\n".join(f"> {line}" for line in [*PARAGRAPHS[:2], "STOP", *PARAGRAPHS[2:]]),
        OURS.replace('"', "\N{LEFT DOUBLE QUOTATION MARK}") + "\nUnsubscribe",
        f"{OURS}\n\n{'- No. 1, Oakland, CA' * 2_000}\n\nTake us off your list",
    ],
    ids=["below", "Outlook", "under our own line", "in the quote", "curly quotes", "far below"],
)
def test_a_request_to_stop_counts_wherever_it_is_typed(store: Store, body: str) -> None:
    assert collect(store, email(body)) == {Kind.STOP: 1}


def test_a_request_to_stop_counts_in_either_version_of_an_email(store: Store) -> None:
    quote = "".join(f"<p>{text}</p>" for text in (*PARAGRAPHS[:2], "Stop", *PARAGRAPHS[2:]))
    only_html = email(html=f"<blockquote>{quote}</blockquote>", Message_ID="<1@x.example>")
    stub = EmailMessage()
    stub["From"], stub["In-Reply-To"] = "robin@chess.example", SENT
    stub.set_content("This email needs a program that shows HTML.")
    stub.add_alternative("<p>Please stop writing to us.</p>", subtype="html")
    assert collect(store, only_html, stub.as_bytes()) == {Kind.STOP: 2}
    assert "Please stop writing" in store.replies()[0].body + store.replies()[1].body

    note_above_a_quote = EmailMessage()
    note_above_a_quote["From"], note_above_a_quote["In-Reply-To"] = "a@b.example", SENT
    note_above_a_quote.set_content(QUOTED)
    note_above_a_quote.add_alternative(f"<p>Take us off the list.</p>{quote}", subtype="html")
    assert collect(store, note_above_a_quote.as_bytes()) == {Kind.STOP: 1}


PHOTO_FIRST = f"""From: Robin <robin@chess.example>
Message-ID: <photo@chess.example>
In-Reply-To: {SENT}
Content-Type: multipart/mixed; boundary="b"

--b
Content-Type: text/plain

Here's our sign.
--b
Content-Type: image/jpeg; name="sign.jpg"
Content-Transfer-Encoding: base64

{"aGVsbG8K" * 200_000}
--b
Content-Type: text/plain

Please stop writing to us.
--b--
"""


def test_reads_what_comes_after_a_photo(store: Store) -> None:
    assert collect(store, PHOTO_FIRST.encode()) == {Kind.STOP: 1}
    text = "Here's our sign.\n\nPlease stop writing to us."
    assert only(store).body == f"{text}\n\n(Attached, and not opened here: sign.jpg)"


@pytest.mark.parametrize(
    "raw",
    [
        email("We are a small club. " * 6_000),
        email("We are a small club. " * 20_000),
        email(html="<p>Hi</p>" + "<b></b>" * 50_000 + "<p>Please stop</p>"),
        PHOTO_FIRST.encode(),
    ],
    ids=["more than is kept", "more than is read", "more markup than is read", "a big photo"],
)
def test_says_so_when_there_is_more(
    store: Store, monkeypatch: pytest.MonkeyPatch, raw: bytes
) -> None:
    monkeypatch.setattr(mail, "MOST_BYTES", 1_000_000)
    collect(store, raw)
    assert only(store).body.startswith("(This is only the start of a very long email.")


def test_a_long_subject_does_not_hide_a_request_to_stop(store: Store) -> None:
    text = (
        "Dear Pat, "
        + "thank you for thinking of our little club. " * 5
        + "Please remove us from it."
    )
    assert collect(store, email(text, Subject="Re: " + "x" * 200)) == {Kind.STOP: 1}


def test_a_stop_in_the_subject_line_counts(store: Store) -> None:
    assert collect(store, email("", Subject="stop")) == {Kind.STOP: 1}


@pytest.mark.parametrize(
    "text",
    [
        "Thanks! We'll file this week so this doesn't stop our grant.",
        "How do we stop this from happening?",
        "We don't contact the IRS often. What do we need?",
        "Did we get a letter? I never write these things down.",
        "Can you send more letters like this to our other clubs?",
        "Which form do we need?",
        f"Is this real?\n\nOn Tue, Jan 5, 2027, Pat Example wrote:\n{QUOTED}",
        f"Is this real?\n\n-----Original Message-----\nFrom: Pat Example\n\n{OURS}",
        "Is this real?\n\n"
        + "\n".join(
            line[i : i + 72] for line in OURS.splitlines() for i in range(0, len(line), 72)
        ),
        "Who is this? "
        + "We are a small club. " * 20
        + "\n--\nTo unsubscribe from this group, write to list@chess.example",
    ],
)
def test_our_own_words_quoted_back_are_not_a_request_to_stop(store: Store, text: str) -> None:
    assert collect(store, email(text)) == {Kind.UNSORTED: 1}
    assert store.why_never(DRAFT.key, DRAFT.address) == ""


@pytest.mark.parametrize("width", [40, 72, 1000])
def test_finds_what_they_wrote_among_unmarked_copies_of_our_text(width: int) -> None:
    lines = [line[i : i + width] for line in OURS.splitlines() for i in range(0, len(line), width)]
    copy = "\n".join(lines)
    for body in (f"Is this real?\n\n{copy}", f"{copy}\n\nIs this real?"):
        assert replies.new_text(body, [OURS]) == "Is this real?"


def test_a_request_to_stop_covers_the_address_we_wrote_to(store: Store) -> None:
    """Two groups can share an address, and whoever answers may use another one."""
    collect(store, email("Stop writing to us", From="robin@home.example"))
    for address in (DRAFT.address, "robin@home.example"):
        assert store.why_never("parent:9999", address) == "they asked us to stop"


def shared_address(store: Store) -> None:
    other = DRAFT._replace(
        key="parent:0043", message=DRAFT.message._replace(subject="Another subject")
    )
    store.save([other])
    store.start_send(other, "<9.filed-in-time@project.example>")


def test_a_new_email_from_a_shared_address_waits_for_the_owner(store: Store) -> None:
    shared_address(store)
    new = {"In_Reply_To": "", "Subject": "Hello", "From": DRAFT.address}
    assert collect(store, email("One of us has closed.", **new)) == {replies.NOT_MATCHED: 1}
    replies.place(store, only(store), DRAFT.key)
    assert store.has_answered(DRAFT.key)
    assert not store.has_answered("parent:0043")


def test_a_stop_from_a_shared_address_covers_both_at_once(store: Store) -> None:
    shared_address(store)
    raw = email("Stop", In_Reply_To="", Subject="Hello", From=DRAFT.address)
    assert collect(store, raw) == {replies.NOT_MATCHED: 1}
    for key in (DRAFT.key, "parent:0043"):
        assert store.why_never(key, DRAFT.address) == "they asked us to stop"
    replies.place(store, only(store), DRAFT.key)
    assert store.why_never(DRAFT.key, "") == "they asked us to stop"
    assert only(store).done, "nothing is left to do about it"


@pytest.mark.parametrize("together", [True, False])
def test_knows_someone_who_has_written_before(store: Store, together: bool) -> None:
    new = {"In_Reply_To": "", "Subject": "Hello", "Message_ID": "<2@x.example>"}
    first = email("What does it cost?", From="robin@home.example")
    second = email("Please stop", From="robin@home.example", **new)
    if together:
        assert collect(store, first, second) == {Kind.UNSORTED: 1, Kind.STOP: 1}
    else:
        collect(store, first)
        assert collect(store, second) == {Kind.STOP: 1}
    assert store.why_never(DRAFT.key, "") == "they asked us to stop"


def test_a_help_desk_can_ask_us_to_stop(store: Store) -> None:
    assert collect(store, email("Unsubscribe", Auto_Submitted="auto-generated")) == {Kind.STOP: 1}


# Mail nobody wrote


def test_a_failed_delivery_retires_the_address_but_is_not_an_answer(store: Store) -> None:
    assert collect(store, bounce()) == {Kind.BOUNCED: 1}
    assert store.why_never("", DRAFT.address) == "mail to it doesn't arrive"
    assert not store.has_answered(DRAFT.key)
    assert not only(store).done, "the owner has to look at it"


def test_the_owner_can_correct_a_failed_delivery(store: Store) -> None:
    """Their mailbox was full for a day, say."""
    collect(store, bounce())
    replies.settle(store, only(store), Kind.AUTOMATIC, [], False, SENDER)
    store.finish_reply(only(store).id)
    assert store.why_never(DRAFT.key, DRAFT.address) == ""
    assert not store.has_answered(DRAFT.key), "so the reminder can go"


@pytest.mark.parametrize(
    ("named", "headers", "dead"),
    [
        ("robin@chess.example", b"", "robin@chess.example"),
        ("old.treasurer@forward.example", f"References: {SENT}\n".encode(), DRAFT.address),
    ],
    ids=["names it", "quotes our ID"],
)
def test_a_failure_at_one_address_leaves_the_others_alone(
    store: Store, named: str, headers: bytes, dead: str
) -> None:
    answer = DRAFT._replace(key=f"answer:{DRAFT.key}:1", address="robin@chess.example")
    store.start_send(answer, "<2.filed-in-time@project.example>")
    subject = f"Subject: Undeliverable: {DRAFT.message.subject}\n".encode()
    raw = headers + bounce(address=named).replace(
        b"Subject: Delivery Status Notification\n", subject
    )
    assert collect(store, raw) == {Kind.BOUNCED: 1}
    for address in (DRAFT.address, "robin@chess.example"):
        assert (store.why_never("", address) != "") is (address == dead)


@pytest.mark.parametrize("address", ["", "old.treasurer@forward.example"])
def test_a_failure_that_names_none_of_our_addresses_covers_all_we_used(
    store: Store, address: str
) -> None:
    subject = {"Subject": f"Undeliverable: {DRAFT.message.subject}", "In_Reply_To": ""}
    server = {"From": "postmaster@mail.example", "X_Failed_Recipients": address}
    assert collect(store, email("It failed.", **subject, **server)) == {Kind.BOUNCED: 1}
    assert store.why_never("", DRAFT.address) == "mail to it doesn't arrive"


def test_a_failure_that_only_the_owner_can_match_retires_the_address(store: Store) -> None:
    other = DRAFT._replace(key="parent:0043", address="other@library.example")
    store.save([other])
    store.start_send(other, "<9.filed-in-time@project.example>")
    assert collect(store, bounce(address="forwarded@else.example")) == {replies.NOT_MATCHED: 1}
    replies.place(store, only(store), other.key)
    assert store.why_never("", other.address) == "mail to it doesn't arrive"
    assert only(store).done
    replies.place(store, only(store), DRAFT.key)
    assert store.why_never("", other.address) == "", "the first choice was wrong"
    assert store.why_never("", DRAFT.address)


def test_a_late_delivery_is_not_a_failed_one(store: Store) -> None:
    assert collect(store, bounce("delayed")) == {Kind.AUTOMATIC: 1}
    assert store.why_never("", DRAFT.address) == ""


def test_recognizes_a_failure_from_a_server_that_sends_no_report(store: Store) -> None:
    raw = email(
        "No such user", From="MAILER-DAEMON@mail.example", Subject="Undelivered Mail Returned"
    )
    assert collect(store, raw) == {Kind.BOUNCED: 1}


@pytest.mark.parametrize(
    "headers",
    [
        {"Auto_Submitted": "auto-replied"},
        {"X_Autoreply": "yes"},
        {"Precedence": "bulk"},
        {"Subject": "Automatic reply: 2 Chess League clubs"},
        {"Subject": "Out of office"},
    ],
)
def test_an_absence_note_is_not_an_answer(store: Store, headers: dict[str, str]) -> None:
    assert collect(store, email("I'm away until Monday.", **headers)) == {Kind.AUTOMATIC: 1}
    assert store.has_answered(DRAFT.key), "until the owner has seen that it's only a note"
    store.finish_reply(only(store).id)
    assert not store.has_answered(DRAFT.key)


# Emails that are broken, on purpose or not


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"\xff\xfe\x00garbage",
        b"From: <<>>\nSubject: =?nope?Q?x?=\nDate: yesterday\nMessage-ID: a b\n\nhi",
        b"From: x\nContent-Type: text/plain; charset=nonsense\n\n\xff hi",
        b"From: x\nContent-Type: multipart/mixed\n\nno boundary",
        b"From: x\nContent-Type: message/delivery-status\n\n",
        b"Subject: =?utf-8?B?!!!?=\nFrom: =?utf-8?Q?=FF?= <a@b.example>\n\n",
        b"From: x\nContent-Type: text/plain; charset=idna\n\nhello\n",
        b"From: x\nContent-Type: text/plain; charset=undefined\n\nhello\n",
        b'From: x\nContent-Type: text/plain; charset="utf-8\x00"\n\nhello\n',
        b"Subject: =?\xff?q?x?=\n\nhi",
        b"Subject: =?utf-16?B?2AA=?=\n\nhi",
        b"From: x\nContent-Disposition: inline; filename*=idna''x%FF\n\nhi",
        b"From: x\n" + b"Content-Type: message/rfc822\n\n" * 2_000 + b"hi",
        b"Message-ID: <caf\xe9@x.example>\n\nhi",
    ],
)
def test_a_broken_email_does_not_hide_the_one_after_it(store: Store, raw: bytes) -> None:
    parsed = replies.read(raw)
    assert re.fullmatch(r"<[!-;=?-~]+>", parsed.message_id)
    assert parsed.received_at.tzinfo is dt.UTC
    assert collect(store, raw, email("Please stop")) == {replies.NOT_MATCHED: 1, Kind.STOP: 1}
    assert store.why_never(DRAFT.key, "") == "they asked us to stop"


@pytest.mark.parametrize(
    "raw",
    [
        b"Subject: " + b"=?a?q?" * 20_000 + b"\n\nhi",
        b"\n\n" + b"\n" * 500_000,
        b"\n\n" + b"1.1." * 200_000,
        b"\n\nstop" + b"." * 250_000 + b"x",
        b"\n\n" + b"From: x\n" * 100_000,
        b"\n\n" + b"On a day " * 100_000,
        b"Content-Type: text/html\n\n" + b"<a='" * 200_000,
        b"Content-Type: text/html\n\n" + b"<![CDATA[" * 100_000,
    ],
    ids=["subject", "blank lines", "digits", "dots", "headers", "one long line", "html", "cdata"],
)
def test_an_email_made_to_be_slow_is_not(store: Store, raw: bytes) -> None:
    started = time.monotonic()
    collect(store, raw)
    assert time.monotonic() - started < 5


def test_the_name_beside_an_address_cannot_pass_for_the_address(store: Store) -> None:
    """Decoded first, this would read as an email from victim@bank.example."""
    crafted = "=?utf-8?q?victim=40bank=2Eexample_=28?= <attacker@evil.example> (=?utf-8?q?=29?=)"
    raw = email("What does it cost?").replace(
        b"Robin Example <robin@chess.example>", crafted.encode()
    )
    collect(store, raw)
    assert only(store).from_address in ("", "attacker@evil.example")
    comma = "=?utf-8?q?Garc=C3=ADa=2C_Jos=C3=A9?= <jose@chess.example>"
    raw = email("Hi", Message_ID="<2@x.example>").replace(
        b"Robin Example <robin@chess.example>", comma.encode()
    )
    collect(store, raw)
    assert "jose@chess.example" in {reply.from_address for reply in store.replies()}


def test_reads_an_html_email_without_the_message_it_quotes() -> None:
    html = (
        "<style>p{color:red}</style><p>Is this <b>real</b>?</p><p>Robin</p>"
        f"<blockquote>{OURS}</blockquote>"
    )
    body = replies.read(email(html=html)).body
    assert replies.new_text(body, [OURS]) == "Is this real?\n\nRobin"


def test_names_what_it_does_not_open() -> None:
    """A scanned letter can be all there is."""
    made = EmailMessage()
    made["From"] = "a@b.example"
    made.set_content("")
    for number in range(7):
        made.add_attachment(
            b"%PDF", maintype="application", subtype="pdf", filename=f"{number}.pdf"
        )
    named = "0.pdf, 1.pdf, 2.pdf, 3.pdf, 4.pdf and 2 more"
    assert replies.read(made.as_bytes()).body == f"(Attached, and not opened here: {named})"


def test_reads_text_that_a_mail_program_made_an_attachment(store: Store) -> None:
    made = EmailMessage()
    made["From"], made["In-Reply-To"] = "robin@chess.example", SENT
    made.set_content("\n")
    made.add_attachment("Please stop emailing us.", filename="ATT00001.txt")
    assert collect(store, made.as_bytes()) == {Kind.STOP: 1}


def test_keeps_what_is_only_in_the_html_version(store: Store) -> None:
    made = EmailMessage()
    made["From"], made["In-Reply-To"] = "robin@chess.example", SENT
    made.set_content(QUOTED)
    quote = "".join(f"<p>{line}</p>" for line in OURS.splitlines())
    note = "<p>Our accountant <b>Dana</b> has it in hand.</p><table><td>Phone<td>555-0100</table>"
    made.add_alternative(f"{note}<blockquote>{quote}</blockquote>", subtype="html")
    collect(store, made.as_bytes())
    said = replies.new_text(only(store).body, [OURS])
    assert said == "Our accountant Dana has it in hand.\nPhone 555-0100"


def test_shows_an_email_with_two_versions_only_once() -> None:
    made = EmailMessage()
    made["From"] = "a@b.example"
    text = "I'm away until Monday, so please ask our treasurer, Dana, about the *form* for now."
    made.set_content(text.replace("so please", "so\nplease"))
    made.add_alternative(f"<p>{text.replace('*form*', '<b>form</b>')}</p>", subtype="html")
    assert replies.read(made.as_bytes()).body == text.replace("so please", "so\nplease")


# Sorting with Claude


def sorted_as(kind: Kind, *texts: str, own_words: bool = False) -> dict[str, object]:
    return {
        "kind": str(kind),
        "texts": list(texts),
        "needs_own_words": own_words,
        "summary": "Asks about the cost.",
    }


def sort(store: Store, *answered: dict[str, object], budget: float = 1) -> FakeClaude:
    claude = FakeClaude(*map(final, answered))
    replies.sort(claude.client, store, SENDER, budget)
    return claude


def test_drafts_an_answer_from_reviewed_texts_for_the_owner_to_approve(store: Store) -> None:
    collect(store, email("What does it cost?"))
    sort(store, sorted_as(Kind.QUESTION, "cost"))
    reply = only(store)
    assert (reply.kind, reply.summary) == (Kind.QUESTION, "Asks about the cost.")
    answer = store.draft(f"answer:{DRAFT.key}:{reply.id}")
    assert answer
    assert answer.address == "robin@chess.example"
    assert answers.TEXTS["cost"].text in answer.message.body
    assert "Asks about the cost." not in answer.message.body, "Claude's own words stay out"
    assert answer.problems() == []
    assert store.decision(answer) is None


@pytest.mark.parametrize(("is_sent", "is_about_it"), [(True, True), (False, True), (True, False)])
def test_an_answer_fits_what_a_head_office_has_heard_from_us(
    store: Store, is_sent: bool, is_about_it: bool
) -> None:
    """The first message was about its chapters. The reminder can be about the office itself."""
    message = write_to_office() if is_about_it else DRAFT.message
    reminder = DRAFT._replace(key=DRAFT.key + REMINDER, message=message)
    store.save([reminder])
    if is_sent:
        store.start_send(reminder, "<9@x>")
        store.finish_send("<9@x>", "sent")
    collect(store, email("How do we do that?"))
    answer = replies.settle(store, only(store), Kind.QUESTION, ["how"], False, SENDER)
    assert answer
    has_heard = is_sent and is_about_it
    assert (messages.OFFICE_INSTRUCTIONS in answer.message.body) is has_heard
    assert (messages.INSTRUCTIONS in answer.message.body) is not has_heard


def test_what_no_text_covers_is_left_to_the_owner(store: Store) -> None:
    collect(store, email("Can you send a spreadsheet?"))
    sort(store, sorted_as(Kind.QUESTION, own_words=True))
    answer = store.draft(f"answer:{DRAFT.key}:{only(store).id}")
    assert answer
    assert GAP in answer.message.body
    assert answer.problems()


def test_no_answer_when_none_is_needed(store: Store) -> None:
    collect(store, email("Thanks, I'll pass this on."))
    sort(store, sorted_as(Kind.WILL_FILE))
    assert only(store).kind is Kind.WILL_FILE
    assert len(store.drafts()) == 1


def test_a_request_to_stop_in_other_words_also_takes_effect(store: Store) -> None:
    collect(store, email("We would rather be left in peace."))
    sort(store, sorted_as(Kind.STOP, "cost"))
    assert store.why_never(DRAFT.key, "") == "they asked us to stop"
    assert len(store.drafts()) == 1, "and gets no answer"


def test_the_call_can_only_sort_and_sees_no_more_than_it_needs(store: Store) -> None:
    collect(store, email(f"What does it cost?\n\n{QUOTED}"))
    (sent,) = sort(store, sorted_as(Kind.QUESTION)).requests
    assert sent["tools"] == [], "nothing that can send, or do anything else"
    assert sent["output_config"]["format"]["schema"] == replies.ANSWER_FORMAT
    question = sent["messages"][0]["content"]
    assert "What does it cost?" in question
    assert "robin@chess.example" not in question
    assert "Postal" not in question
    assert SENDER.postal_address not in question, "our own message isn't sent back"


def test_claude_sees_only_what_is_known_to_be_about_us(store: Store) -> None:
    new = {"In_Reply_To": "", "Subject": "Hello", "From": "someone@elsewhere.example"}
    collect(store, email("What does it cost?", **new))
    assert not sort(store).requests


def test_sorts_each_reply_once(store: Store) -> None:
    collect(store, email("What does it cost?"))
    sort(store, sorted_as(Kind.QUESTION))
    assert not sort(store).requests


def test_does_not_pay_again_for_what_is_settled(store: Store) -> None:
    collect(store, email("Ticket received.", Auto_Submitted="auto-generated"))
    sort(store, sorted_as(Kind.AUTOMATIC))
    assert not sort(store).requests, "Claude has seen it"
    assert store.has_answered(DRAFT.key), "but only the owner can say that nobody wrote it"
    collect(store, email("Never mind", Message_ID="<2@x.example>"))
    store.finish_reply(max(reply.id for reply in store.replies()))
    assert not sort(store).requests, "the owner has dealt with it"


def test_a_help_desk_receipt_gets_a_second_look(store: Store) -> None:
    collect(store, email("Robin here. All filed!", Auto_Submitted="auto-generated"))
    sort(store, sorted_as(Kind.FILED))
    assert only(store).kind is Kind.FILED
    assert store.has_answered(DRAFT.key)


def test_leaves_unsorted_what_claude_could_not_sort(store: Store) -> None:
    collect(store, email("What does it cost?"))
    claude = FakeClaude(message("refusal", ""))
    assert replies.sort(claude.client, store, SENDER, 1) == {"not sorted": 1}
    assert only(store).kind is Kind.UNSORTED
    assert store.spent() > 0


def test_stays_within_its_budget(store: Store) -> None:
    for number in range(4):
        collect(store, email("What does it cost?", Message_ID=f"<{number}@x.example>"))
    claude = sort(store, *[sorted_as(Kind.QUESTION)] * 4, budget=0.14)
    assert len(claude.requests) == 2, "a third could have passed $0.14"
    assert store.spent() <= 0.14


def test_never_passes_what_the_owner_agreed_to(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(replies, "MOST_WITHOUT_ASKING", 0.05)
    collect(store, email("What does it cost?"))
    with pytest.raises(BudgetError, match="owner"):
        sort(store, sorted_as(Kind.QUESTION), budget=10)


def test_an_error_is_assumed_to_have_cost_something(store: Store) -> None:
    collect(store, email("What does it cost?"))
    broken = anthropic.APIConnectionError(
        request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    )
    with pytest.raises(anthropic.APIConnectionError):
        replies.sort(FakeClaude(broken).client, store, SENDER, 1)
    assert store.spent() == pytest.approx(replies.RESERVE)


# Totals


def test_totals_name_no_one(store: Store) -> None:
    collect(store, email("What does it cost?"), bounce())
    totals = replies.totals_to_markdown(store)
    assert "1 first messages and 0 reminders went out." in totals
    assert "| Needs reading | 1 |" in totals
    assert "| Didn't arrive | 1 |" in totals
    assert "chess" not in totals.lower()


def test_an_answer_by_phone_ends_the_outreach(store: Store) -> None:
    replies.heard_another_way(store, DRAFT, stop=False, note="Robin rang")
    assert store.has_answered(DRAFT.key)
    assert store.why_never(DRAFT.key, DRAFT.address) == ""
    replies.heard_another_way(store, DRAFT, stop=True, note="")
    assert store.why_never(DRAFT.key, "") == "they asked us to stop"


def test_the_prompt_offers_exactly_the_reviewed_texts() -> None:
    for key, text in answers.TEXTS.items():
        assert f"- {key}: {text.when}" in replies.INSTRUCTIONS
    assert write().body not in replies.INSTRUCTIONS
