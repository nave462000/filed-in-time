"""The send and replies commands, with a stand-in for the mail server."""

from __future__ import annotations

import datetime as dt
import subprocess
import urllib.parse
from email import message_from_bytes
from pathlib import Path

import pytest
from conftest import MailServers
from fake_claude import FakeClaude, final
from made_up import DECEMBER_2023, chapter, head_office, write_irs_files
from test_mail import TOML
from test_outreach import NOTES, SENDER, run
from test_replies import email, sorted_as

from filed_in_time import cli, mail
from filed_in_time.deadlines import Month
from filed_in_time.store import Kind, open_store

pytestmark = pytest.mark.usefixtures("clock")

KEY = "parent:0042"
JANUARY_6 = dt.datetime(2027, 1, 6, 9, tzinfo=dt.UTC)


@pytest.fixture(autouse=True)
def password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(mail.PASSWORD_VARIABLE, "secret")
    monkeypatch.setattr("filed_in_time.sending._GAP", 0)


@pytest.fixture
def data(tmp_path: Path) -> Path:
    """A folder with one approved email, ready to go, and sending turned on."""
    write_irs_files(tmp_path, now=[head_office(9), chapter(1)], last_filed={1: DECEMBER_2023})
    (tmp_path / "parents.toml").write_text(NOTES)
    (tmp_path / "sender.toml").write_text(SENDER)
    (tmp_path / "mail.toml").write_text(TOML + "enabled = true\n")
    run(tmp_path, "parents", "--draft", "--today", "2027-01-05")
    with open_store(tmp_path) as store:
        (draft,) = store.drafts()
        store.approve(draft.key, draft.fingerprint)
    return tmp_path


def state(data: Path) -> list[str]:
    with open_store(data) as store:
        return [send.state for send in store.sends()]


def test_send_only_looks_unless_told_otherwise(
    data: Path, servers: MailServers, capsys: pytest.CaptureFixture[str]
) -> None:
    run(data, "send")
    said = capsys.readouterr().out
    assert "1 can go out by email now, 0 through a web form, and 0 have to wait." in said
    assert "- Chess League: clubs@chess.example" in said
    assert "Nothing was sent." in said
    assert "waiting for your decision" not in said
    assert servers.smtp.delivered == []
    assert state(data) == []


def test_send_says_what_still_needs_a_decision(
    data: Path, servers: MailServers, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_store(data) as store:
        store.edit(KEY, "help@chess.example", store.drafts()[0].message)
    run(data, "send", "--now")
    said = capsys.readouterr().out
    assert "0 can go out by email now" in said
    assert "Still waiting for your decision: 1." in said
    assert servers.smtp.delivered == []


def test_the_rehearsal_in_the_guide_works(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """It's the owner's only try before real people hear from us, so its own command runs here."""
    guide = (Path(__file__).parent.parent / "docs" / "sending.md").read_text()
    command = (
        guide.partition("## Trying it on yourself first")[2].split("```")[1].removeprefix("bash")
    )
    here = tmp_path / "elsewhere"
    here.mkdir()
    (here / "data").symlink_to(data)
    subprocess.run(["bash", "-c", command], cwd=here, check=True)  # noqa: S603, S607
    rehearsal = data / "rehearsal"
    run(rehearsal, "parents", "--draft", "--today", "2027-01-05")
    with open_store(rehearsal) as store:
        (draft,) = store.drafts()
        store.approve(draft.key, draft.fingerprint)
    capsys.readouterr()
    run(rehearsal, "send")
    assert "1 can go out by email now" in capsys.readouterr().out


def test_send_now_sends_what_was_approved_once(
    data: Path, servers: MailServers, capsys: pytest.CaptureFixture[str]
) -> None:
    for _ in range(2):
        run(data, "send", "--now")
    ((address, raw),) = servers.smtp.delivered
    assert address == "clubs@chess.example"
    assert b"Chess League" in raw
    assert "Sent: Chess League" in capsys.readouterr().out
    assert state(data) == ["sent"]


def test_send_now_refuses_while_sending_is_off(data: Path, servers: MailServers) -> None:
    (data / "mail.toml").write_text(TOML)
    with pytest.raises(SystemExit, match="sending is off"):
        run(data, "send", "--now")
    (data / "mail.toml").unlink()
    with pytest.raises(SystemExit, match=r"docs/sending\.md"):
        run(data, "send", "--now")
    assert servers.smtp.delivered == []


def test_send_now_refuses_while_nobody_has_signed(data: Path, servers: MailServers) -> None:
    """Someone could fill in the blanks of a draft by hand and never say who they are."""
    (data / "sender.toml").unlink()
    with pytest.raises(SystemExit, match="nobody has signed the messages"):
        run(data, "send", "--now")
    assert servers.smtp.delivered == []


def test_send_explains_what_has_to_wait(
    data: Path, servers: MailServers, capsys: pytest.CaptureFixture[str]
) -> None:
    newer = ("2026-12-07", "2027-01-04")
    write_irs_files(
        data, now=[head_office(9), chapter(1)], last_filed={1: Month(2026, 12)}, published=newer
    )
    run(data, "send", "--now")
    assert "The group has filed or left the IRS list since" in capsys.readouterr().out
    assert servers.smtp.delivered == []


def test_a_group_that_is_gone_from_the_newest_file_does_not_hear(
    data: Path, servers: MailServers, capsys: pytest.CaptureFixture[str]
) -> None:
    """Ten rows of the real file can't be read. The active list may not have changed since."""
    write_irs_files(
        data,
        now=[head_office(9), chapter(1)],
        last_filed={},
        published=("2026-12-07", "2027-01-04"),
    )
    run(data, "send", "--now")
    assert "The group has filed or left the IRS list since" in capsys.readouterr().out
    assert servers.smtp.delivered == []


def test_a_head_office_hears_nothing_more_once_it_has_filed(
    data: Path, servers: MailServers, capsys: pytest.CaptureFixture[str]
) -> None:
    """Most of them have never sent an e-Postcard, so the active list has to show it."""
    late, fine = Month(2023, 8), Month(2025, 12)
    office, club = head_office(9, last_return=late, filing_code="01"), chapter(1, last_return=fine)
    write_irs_files(data, now=[office, club])
    run(data, "parents", "--draft", "--replace", "--today", "2027-01-05")
    with open_store(data) as store:
        (draft,) = store.drafts()
        store.approve(draft.key, draft.fingerprint)
    run(data, "send")
    assert "1 can go out by email now" in capsys.readouterr().out
    write_irs_files(
        data,
        now=[office._replace(last_return=Month(2024, 8)), club],
        published=("2027-01-04", "2027-01-04"),
    )
    run(data, "send", "--now")
    assert "The head office has filed or left the IRS list since" in capsys.readouterr().out
    assert servers.smtp.delivered == []


def test_a_broken_connection_is_explained(data: Path, servers: MailServers) -> None:
    servers.smtp.after_message = lambda address: b""
    with pytest.raises(SystemExit, match="the review page asks you whether it went out"):
        run(data, "send", "--now")
    assert state(data) == ["started"]
    servers.smtp.after_message = lambda address: b"250 2.0.0 queued"
    run(data, "send", "--now")
    assert len(servers.smtp.delivered) == 1, "it may have arrived, so there's no second copy"


def test_a_copy_in_the_sent_folder_settles_what_was_cut_off(
    data: Path, servers: MailServers
) -> None:
    servers.smtp.after_message = lambda address: b""
    with pytest.raises(SystemExit):
        run(data, "send", "--now")
    servers.imap.put(servers.smtp.delivered[0][1], JANUARY_6, "Sent", "\\Sent")
    run(data, "replies")
    assert state(data) == ["sent"]


def test_send_needs_the_irs_files(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="Run: filed-in-time fetch"):
        run(tmp_path, "send")


# Replies


def test_replies_looks_nowhere_before_anything_was_sent(
    data: Path, servers: MailServers, capsys: pytest.CaptureFixture[str]
) -> None:
    run(data, "replies")
    assert "Nothing has gone out" in capsys.readouterr().out
    assert servers.imap.log == []


def test_reading_goes_on_where_it_broke_off(data: Path, servers: MailServers) -> None:
    run(data, "send", "--now")
    servers.imap.put(email("Please stop", From="clubs@chess.example"), JANUARY_6)
    servers.imap.put(email("Hello", Message_ID="<2@x.example>"), JANUARY_6, "Zoo")
    servers.imap.closed = {"Zoo"}
    with pytest.raises(SystemExit, match="folder Zoo"):
        run(data, "replies")
    with open_store(data) as store:
        assert store.why_never(KEY, "") == "they asked us to stop", "what was read counts"
    servers.imap.closed = set()
    servers.imap.log.clear()
    run(data, "replies")
    assert sum("FETCH" in line for line in servers.imap.log) == 1
    with open_store(data) as store:
        assert len(store.replies()) == 2


def test_replies_reads_sorts_and_counts(
    data: Path,
    servers: MailServers,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run(data, "send", "--now")
    servers.imap.put(email("What does it cost?", From="clubs@chess.example"), JANUARY_6)
    claude = FakeClaude(final(sorted_as(Kind.QUESTION, "cost")))
    monkeypatch.setattr("anthropic.Anthropic", lambda max_retries: claude.client)
    capsys.readouterr()
    run(data, "replies", "--ask-claude")
    said = capsys.readouterr().out
    assert "1 new: 1 needs reading" in said
    assert "1 sorted: 1 has a question" in said
    with open_store(data) as store:
        assert [draft.key for draft in store.drafts()] == [KEY, f"answer:{KEY}:1"]

    run(data, "replies", "--totals")
    totals = capsys.readouterr().out
    assert "| Has a question | 1 |" in totals
    assert "chess" not in totals.lower()


def test_replies_without_claude_costs_nothing(
    data: Path, servers: MailServers, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(data, "send", "--now")
    servers.imap.put(email("What does it cost?", From="clubs@chess.example"), JANUARY_6)
    monkeypatch.setattr("anthropic.Anthropic", None)
    run(data, "replies")
    with open_store(data) as store:
        assert store.spent() == 0
        assert store.replies()[0].kind is Kind.UNSORTED


@pytest.mark.parametrize("command", [("replies",), ("send", "--now")])
def test_nothing_happens_when_the_mailbox_cannot_be_read(
    data: Path, servers: MailServers, command: tuple[str, ...]
) -> None:
    run(data, "send", "--now")
    servers.imap.refuses = "SEARCH"
    with pytest.raises(SystemExit, match="couldn't read the whole mailbox, so nothing goes out"):
        run(data, *command)
    assert len(servers.smtp.delivered) == 1


def test_asks_for_the_password_when_it_is_not_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(mail.PASSWORD_VARIABLE, raising=False)
    monkeypatch.setattr("getpass.getpass", lambda prompt: "typed")
    assert cli._password() == "typed"


# Before a reminder goes out


@pytest.fixture
def reminded(data: Path, servers: MailServers, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Three weeks after the first message, with an approved reminder that nothing holds back."""
    run(data, "send", "--now")
    later = dt.date(2027, 1, 27)
    monkeypatch.setattr("filed_in_time.cli._today", lambda: later)
    monkeypatch.setattr("filed_in_time.store._now", lambda: f"{later}T17:00:00+00:00")
    fresh = ("2027-01-20", "2027-01-20")
    write_irs_files(
        data, now=[head_office(9), chapter(1)], last_filed={1: DECEMBER_2023}, published=fresh
    )
    run(data, "parents", "--remind", "--today", str(later))
    with open_store(data) as store:
        reminder = store.draft(f"{KEY}:reminder")
        assert reminder
        store.approve(reminder.key, reminder.fingerprint)
    servers.smtp.delivered.clear()
    return data


def test_the_reminder_goes_out_if_nobody_wrote(reminded: Path, servers: MailServers) -> None:
    run(reminded, "send", "--now")
    assert len(servers.smtp.delivered) == 1


def unsubscribe_button(raw: bytes, person: str) -> bytes:
    """The new email a mail program sends when someone presses Unsubscribe."""
    link = message_from_bytes(raw)["List-Unsubscribe"].strip("<>")
    subject = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query)["subject"][0]
    return email("Sent by a mail program.", From=person, Subject=subject, In_Reply_To="")


BROKEN = b"From: x@evil.example\nContent-Type: text/plain; charset=idna\n\nhello\n"
COMMA_IN_NAME = '"Garc\u00eda, Jos\u00e9" <clubs@chess.example>'
NEW = {"In_Reply_To": "", "Subject": "Your email"}
"""Headers of a new email that says nothing about ours."""


@pytest.mark.parametrize(
    ("mails", "folder"),
    [
        ([email("Stop", From="clubs@chess.example", **NEW)], "INBOX"),
        ([email("Stop", From="clubs@chess.example", **NEW)], "Archive"),
        ([BROKEN, email("Stop", From="clubs@chess.example", **NEW)], "INBOX"),
        ([email("Stop", From=COMMA_IN_NAME, **NEW)], "INBOX"),
        ([email("Stop", From="colleague@elsewhere.example")], "INBOX"),
        ([email("Hi", From="stranger@elsewhere.example", **NEW)], "INBOX"),
        ([email("We filed it.", Precedence="bulk")], "INBOX"),
        ([email("We filed it.", Auto_Submitted="auto-generated")], "INBOX"),
    ],
    ids=[
        "a new email", "archived", "after a broken one", "a name with a comma", "a colleague",
        "someone unknown", "labelled as bulk", "labelled as automatic",
    ],
)  # fmt: skip
def test_send_now_reads_the_mailbox_first(
    reminded: Path, servers: MailServers, mails: list[bytes], folder: str
) -> None:
    """The owner didn't run `replies`, but somebody has written."""
    for raw in mails:
        servers.imap.put(raw, JANUARY_6, folder)
    run(reminded, "send", "--now")
    assert servers.smtp.delivered == []


def test_the_unsubscribe_button_works_for_someone_it_was_forwarded_to(
    data: Path, servers: MailServers
) -> None:
    run(data, "send", "--now")
    raw = unsubscribe_button(servers.smtp.delivered[0][1], "robin@home.example")
    servers.imap.put(raw, JANUARY_6)
    run(data, "replies")
    with open_store(data) as store:
        assert store.why_never(KEY, "") == "they asked us to stop"
        assert store.unplaced() == 0


def test_an_email_the_server_withholds_holds_everything_back(
    reminded: Path, servers: MailServers, capsys: pytest.CaptureFixture[str]
) -> None:
    servers.imap.put(email("Stop"), JANUARY_6)
    servers.imap.withheld = {1}
    run(reminded, "send", "--now")
    assert "Nothing goes out until you've said who these are about: 1" in capsys.readouterr().out
    assert servers.smtp.delivered == []
