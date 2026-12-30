"""The rules about approval, tested where they're enforced."""

from __future__ import annotations

import datetime as dt
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from made_up import MAY
from test_messages import AS_OF, write
from test_research import TARGET

from filed_in_time import messages
from filed_in_time.messages import UNKNOWN_SENDER, Message, Sender
from filed_in_time.store import (
    _STEPS,
    ApprovalError,
    Draft,
    Evidence,
    HandCheck,
    Kind,
    Source,
    Store,
    StoreError,
    Subject,
    open_store,
)

DRAFT = Draft(
    key="parent:0042",
    organization="Chess League",
    recipient="Membership desk",
    channel="email",
    address="clubs@chess.example",
    message=write(),
    as_of=AS_OF,
    due=MAY,
    evidence=(
        Evidence(
            "A claim", "https://chess.example", AS_OF, "a quote", "2026-10", "found on the page"
        ),
    ),
)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    with open_store(tmp_path) as opened:
        opened.save([DRAFT])
        yield opened


def ask_to_stop(store: Store, organization: str, person: str = "robin@home.example") -> None:
    """As if an email that asks us to stop had come in."""
    when = dt.datetime(2027, 1, 6, tzinfo=dt.UTC)
    message_id = f"<stop.{organization}.{person}>"
    store.save_reply(message_id, organization, person, when, "", "Stop", Kind.STOP)


def bounce_back(store: Store, organization: str, address: str = "") -> None:
    """As if a message had come back undelivered."""
    when = dt.datetime(2027, 1, 6, tzinfo=dt.UTC)
    message_id = f"<failed.{organization}.{address}>"
    store.save_reply(
        message_id, organization, "", when, "", "", Kind.BOUNCED, failed_address=address
    )


def current(store: Store) -> Draft:
    draft = store.draft(DRAFT.key)
    assert draft
    return draft


def test_a_draft_comes_back_as_it_was_saved(store: Store) -> None:
    assert store.drafts() == [DRAFT]


def test_nothing_is_approved_to_begin_with(store: Store) -> None:
    assert store.approved() == []


def test_approval_covers_the_exact_draft(store: Store) -> None:
    store.approve(DRAFT.key, DRAFT.fingerprint)
    assert store.approved() == [DRAFT]


@pytest.mark.parametrize(
    ("address", "message"),
    [
        ("other@chess.example", DRAFT.message),
        (DRAFT.address, DRAFT.message._replace(subject=DRAFT.message.subject + "!")),
        (DRAFT.address, DRAFT.message._replace(body=DRAFT.message.body.replace("Hello", "Hi"))),
    ],
)
def test_changing_anything_cancels_the_approval(
    store: Store, address: str, message: Message
) -> None:
    store.approve(DRAFT.key, DRAFT.fingerprint)
    store.edit(DRAFT.key, address, message)
    assert store.decision(current(store)) is None
    assert store.approved() == []


def test_even_a_change_made_behind_the_programs_back_cancels_it(tmp_path: Path) -> None:
    with open_store(tmp_path) as store:
        store.save([DRAFT])
        store.approve(DRAFT.key, DRAFT.fingerprint)
    with sqlite3.connect(tmp_path / "filed-in-time.sqlite3") as raw:
        raw.execute("UPDATE drafts SET address = 'someone@else.example'")
    with open_store(tmp_path) as store:
        assert store.approved() == []


def test_a_draft_that_changed_while_it_was_being_read_is_not_approved(store: Store) -> None:
    store.edit(DRAFT.key, "other@chess.example", DRAFT.message)
    with pytest.raises(ApprovalError, match="changed since you opened it"):
        store.approve(DRAFT.key, DRAFT.fingerprint)
    assert store.approved() == []


@pytest.mark.parametrize(
    ("address", "message", "reason"),
    [
        ("clubs@chess.example", Message("Hi", "Just a note."), "how to opt out"),
        ("clubs@chess.example, press@news.example", DRAFT.message, "one complete address"),
        ("", DRAFT.message, "one complete address"),
    ],
)
def test_a_draft_with_a_problem_cannot_be_approved(
    store: Store, address: str, message: Message, reason: str
) -> None:
    store.edit(DRAFT.key, address, message)
    with pytest.raises(ApprovalError, match=reason):
        store.approve(DRAFT.key, current(store).fingerprint)
    assert store.approved() == []


def test_new_filing_instructions_take_back_every_earlier_approval(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the IRS changes its rules, a message approved before that mustn't go out."""
    store.approve(DRAFT.key, DRAFT.fingerprint)
    monkeypatch.setattr(messages, "INSTRUCTIONS", "HOW TO FILE\n\nA newer, reviewed text.")
    assert store.approved() == []


def test_the_latest_decision_counts(store: Store) -> None:
    store.approve(DRAFT.key, DRAFT.fingerprint)
    store.reject(DRAFT.key, "Wrong contact")
    assert store.approved() == []
    decision = store.decision(DRAFT)
    assert decision
    assert (decision.verdict, decision.reason) == ("rejected", "Wrong contact")


@pytest.mark.parametrize(
    "change", ["UPDATE decisions SET verdict = 'approved'", "DELETE FROM decisions"]
)
def test_the_record_of_decisions_cannot_be_rewritten(tmp_path: Path, change: str) -> None:
    with open_store(tmp_path) as store:
        store.save([DRAFT])
        store.reject(DRAFT.key, "Wrong group")
    with (
        sqlite3.connect(tmp_path / "filed-in-time.sqlite3") as raw,
        pytest.raises(sqlite3.IntegrityError, match="a decision can't be"),
    ):
        raw.execute(change)


def test_new_drafts_never_replace_one_the_owner_has_decided_on(store: Store) -> None:
    store.approve(DRAFT.key, DRAFT.fingerprint)
    newer = DRAFT._replace(address="new@chess.example", as_of=dt.date(2027, 1, 7))
    assert store.save([newer]) == 1
    assert store.drafts() == [DRAFT]


def test_signing_fills_in_every_missing_sender(store: Store) -> None:
    unsigned = DRAFT._replace(
        key="parent:0043",
        message=DRAFT.message._replace(body="\n".join(UNKNOWN_SENDER)),
    )
    store.save([unsigned])
    store.sign(Sender("Pat Example", "1 Example Street"))
    signed = store.draft("parent:0043")
    assert signed
    assert signed.message.body == "Pat Example\n1 Example Street"


def test_refuses_a_database_from_another_version(tmp_path: Path) -> None:
    with sqlite3.connect(tmp_path / "filed-in-time.sqlite3") as raw:
        raw.execute("CREATE TABLE drafts (id INTEGER)")
    with pytest.raises(StoreError, match="another version"), open_store(tmp_path):
        pass


def test_an_approval_that_was_cancelled_never_comes_back(store: Store) -> None:
    store.approve(DRAFT.key, DRAFT.fingerprint)
    store.edit(DRAFT.key, "new@chess.example", DRAFT.message)
    store.edit(DRAFT.key, DRAFT.address, DRAFT.message)
    assert current(store).fingerprint == DRAFT.fingerprint
    assert store.approved() == [], "even though it reads as it did"
    store.approve(DRAFT.key, DRAFT.fingerprint)
    store.save([DRAFT], replace=True)
    assert store.approved() == [], "starting over needs a new approval, too"


def test_nothing_waits_for_another_command_to_finish(tmp_path: Path) -> None:
    """Research can run for an hour. Someone may ask us to stop meanwhile."""
    with open_store(tmp_path) as research, open_store(tmp_path) as page:
        research.save_sample([TARGET])
        assert len(page.sample()) == 1
        ask_to_stop(page, "parent:0042", "a@x.example")
        assert research.why_never("parent:0042", "")


def test_several_changes_are_made_together_or_not_at_all(store: Store) -> None:
    broken = DRAFT._replace(evidence=(DRAFT.evidence[0]._replace(claim=None),))  # type: ignore[arg-type]
    with pytest.raises(sqlite3.IntegrityError):
        store.save([broken])
    assert current(store) == DRAFT


def test_someone_who_rang_has_no_address_and_blocks_no_one_else(store: Store) -> None:
    ask_to_stop(store, "parent:0042", "")
    assert store.why_never("parent:0042", "")
    assert store.why_never("parent:0043", "") == ""
    ask_to_stop(store, "", "a@x.example")
    assert store.why_never("", "b@x.example") == ""


def test_a_failed_delivery_covers_only_the_address_it_names(store: Store) -> None:
    store.start_send(DRAFT, "<1@x>")
    store.start_send(DRAFT._replace(key="answer:parent:0042:1", address="robin@x.example"), "<2@x>")
    bounce_back(store, DRAFT.key, "robin@x.example")
    assert store.why_never("", "robin@x.example") == "mail to it doesn't arrive"
    assert store.why_never("", DRAFT.address) == ""


def test_remembers_how_far_each_folder_was_read(store: Store) -> None:
    for folder, numbering, number in (("a", "1", 5), ("a", "1", 3), ("b", "1", 9), ("b", "2", 4)):
        store.has_read("us at x.example", folder, numbering, number)
    store.has_read("us at y.example", "a", "1", 7)
    assert store.read_to("us at x.example") == {"a": ("1", 5), "b": ("2", 4)}


def test_two_spellings_of_a_web_address_are_one(store: Store) -> None:
    bounce_back(store, "", "https://www.Chess.example/contact/")
    assert store.why_never("", "http://chess.example/contact#form")
    assert not store.why_never("", "https://chess.example/about")


def test_the_release_before_can_still_open_the_file(tmp_path: Path) -> None:
    """It refuses a newer layout, but it doesn't mind tables that it doesn't know."""
    about = Subject(TARGET.ein, TARGET.last_filed, MAY)
    with open_store(tmp_path) as store:
        for due in (dt.date(2027, 11, 15), MAY):
            store.save_deadlines({f"group:{TARGET.ein}": due})
        store.save_deadlines({"group:000000008": MAY})  # Another window looked someone else up.
        assert store.deadline(f"group:{TARGET.ein}") == MAY
        assert store.deadline("group:000000009") is None
        store.save([DRAFT._replace(subjects=(about,))])
        assert store.drafts()[0].subjects == (about,)
    with sqlite3.connect(tmp_path / "filed-in-time.sqlite3") as file:
        (layout,) = file.execute("PRAGMA user_version").fetchone()
        assert layout == len(_STEPS) == 5, "with a new step, going back needs a plan"
        # When it writes a draft again, it leaves no deadlines behind that aren't in there.
        file.execute("PRAGMA foreign_keys = ON")
        file.execute("DELETE FROM drafts")
        assert file.execute("SELECT count(*) FROM draft_deadlines").fetchone() == (0,)


def test_upgrades_an_older_database_and_keeps_what_is_in_it(tmp_path: Path) -> None:
    old = sqlite3.connect(tmp_path / "filed-in-time.sqlite3")
    old.executescript(f"{_STEPS[0]} PRAGMA user_version = 1;")
    group = (TARGET.ein, TARGET.to_json())
    message = DRAFT.message
    old.execute(
        "INSERT INTO drafts (key, organization, recipient, channel, address, subject, body, "
        "as_of, due) VALUES (?, 'Chess League', 'Desk', 'email', ?, ?, ?, '2026-12-07', ?)",
        (DRAFT.key, DRAFT.address, message.subject, message.body, MAY.isoformat()),
    )
    old.execute(
        "INSERT INTO decisions (draft_key, verdict, fingerprint, reason, decided_at) "
        "VALUES (?, 'approved', ?, '', '2026-12-29T00:00:00+00:00')",
        (DRAFT.key, DRAFT.fingerprint),
    )
    old.execute("INSERT INTO sample (ein, position, target) VALUES (?, 7, ?)", group)
    old.execute(
        "INSERT INTO findings (ein, answer, page_checks, found_at) "
        "VALUES (?, '{\"contact\": null}', '{}', '2026-12-29T00:00:00+00:00')",
        group[:1],
    )
    old.execute(
        "INSERT INTO hand_checks (ein, same_group, usable, note, checked_on) "
        "VALUES (?, 'yes', 'no', 'Closed', '2026-12-29')",
        group[:1],
    )
    old.execute(
        "INSERT INTO calls (ein, called_at, model, stop_reason, usage, cost_usd, request_id) "
        "VALUES ('000000001', '2026-12-29T00:00:00+00:00', 'm', 'end_turn', '{}', 0.25, '')"
    )
    old.commit()
    old.close()
    for _ in range(2):  # Opening it a second time changes nothing.
        with open_store(tmp_path) as store:
            assert [draft.message for draft in store.approved()] == [message]
            assert store.costs() == [0.25]
            assert store.spent() == 0.25
            (finding,) = store.findings()
            assert finding.source is Source.CLAUDE
            assert finding.answer == {"contact": None}
            assert finding.hand_check == HandCheck("yes", "no", "Closed", dt.date(2026, 12, 29))


def test_a_new_answer_needs_a_new_hand_check(store: Store) -> None:
    store.save_sample([TARGET])
    store.save_finding(TARGET, {"contact": None}, {})
    store.save_hand_check(TARGET.ein, HandCheck("yes", "no", "", dt.date(2026, 12, 29)))
    store.save_finding(TARGET, {"contact": {}}, {})
    (finding,) = store.findings()
    assert finding.answer == {"contact": {}}
    assert finding.hand_check is None
