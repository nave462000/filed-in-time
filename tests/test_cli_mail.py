"""The send and replies commands, with a stand-in for the mail server."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from email.message import EmailMessage
from pathlib import Path

import pytest
from fake_claude import FakeClaude, final
from made_up import DECEMBER_2023, chapter, write_irs_files
from test_mail import TOML
from test_outreach import NOTES, SENDER, run
from test_replies import email, sorted_as

from filed_in_time import cli, mail
from filed_in_time.deadlines import Month
from filed_in_time.mail import Settings
from filed_in_time.store import Kind, open_store

pytestmark = pytest.mark.usefixtures("clock")

KEY = "parent:0042"


class FakeServer:
    """Stands in for SmtpMailer. Counts connections, and can break on the first message."""

    connections = 0
    emails: list[EmailMessage]
    breaks = False

    def __call__(self, settings: Settings, password: str) -> FakeServer:
        assert password == "secret"  # noqa: S105
        return self

    def __enter__(self) -> FakeServer:
        self.connections += 1
        self.emails = []
        return self

    def __exit__(self, *args: object) -> None:
        pass

    def send(self, message: EmailMessage) -> None:
        if self.breaks:
            raise ConnectionResetError("reset by peer")
        self.emails.append(message)


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> FakeServer:
    fake = FakeServer()
    monkeypatch.setattr(mail, "SmtpMailer", fake)
    monkeypatch.setenv(mail.PASSWORD_VARIABLE, "secret")
    return fake


@pytest.fixture
def data(tmp_path: Path) -> Path:
    """A folder with one approved email, ready to go, and sending turned on."""
    write_irs_files(tmp_path, now=[chapter(1)], last_filed={1: DECEMBER_2023})
    (tmp_path / "parents.toml").write_text(NOTES)
    (tmp_path / "sender.toml").write_text(SENDER)
    (tmp_path / "mail.toml").write_text(TOML + 'imap_host = "imap.x.example"\nenabled = true\n')
    run(tmp_path, "parents", "--draft", "--today", "2027-01-05")
    with open_store(tmp_path) as store:
        (draft,) = store.drafts()
        store.approve(draft.key, draft.fingerprint)
    return tmp_path


def state(data: Path) -> list[str]:
    with open_store(data) as store:
        return [send.state for send in store.sends()]


def test_send_only_looks_unless_told_otherwise(
    data: Path, server: FakeServer, capsys: pytest.CaptureFixture[str]
) -> None:
    run(data, "send")
    said = capsys.readouterr().out
    assert "1 can go out by email now, 0 through a web form, and 0 have to wait." in said
    assert "- Chess League: clubs@chess.example" in said
    assert "Nothing was sent." in said
    assert "waiting for your decision" not in said
    assert server.connections == 0
    assert state(data) == []


def test_send_says_what_still_needs_a_decision(
    data: Path, server: FakeServer, capsys: pytest.CaptureFixture[str]
) -> None:
    run(data, "parents", "--draft", "--replace", "--today", "2027-01-05")
    with open_store(data) as store:
        store.edit(KEY, "help@chess.example", store.drafts()[0].message)
    run(data, "send", "--now")
    said = capsys.readouterr().out
    assert "0 can go out by email now" in said
    assert "Still waiting for your decision: 1." in said
    assert server.connections == 0


def test_send_now_sends_what_was_approved(
    data: Path, server: FakeServer, capsys: pytest.CaptureFixture[str]
) -> None:
    run(data, "send", "--now")
    assert [message["To"] for message in server.emails] == ["clubs@chess.example"]
    assert "Sent: Chess League" in capsys.readouterr().out
    assert state(data) == ["sent"]
    run(data, "send", "--now")
    assert server.connections == 1, "nothing left to send, so no connection either"


def test_send_now_refuses_while_sending_is_off(data: Path, server: FakeServer) -> None:
    (data / "mail.toml").write_text(TOML)
    with pytest.raises(SystemExit, match="sending is off"):
        run(data, "send", "--now")
    (data / "mail.toml").unlink()
    with pytest.raises(SystemExit, match=r"docs/sending\.md"):
        run(data, "send", "--now")
    assert server.connections == 0


def test_send_explains_what_has_to_wait(
    data: Path, server: FakeServer, capsys: pytest.CaptureFixture[str]
) -> None:
    filed = {1: Month(2026, 12)}
    write_irs_files(data, now=[chapter(1)], last_filed=filed)
    with open_store(data) as store:
        store.save_standings({})
        store._connection.execute("DELETE FROM standings")
    run(data, "send", "--now")
    assert "The group has filed or left the IRS list since" in capsys.readouterr().out
    assert server.connections == 0


def test_a_broken_connection_is_explained(data: Path, server: FakeServer) -> None:
    server.breaks = True
    with pytest.raises(SystemExit, match="the review page asks you whether it went out"):
        run(data, "send", "--now")
    assert state(data) == ["started"]


def test_send_needs_the_irs_files(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="Run: filed-in-time fetch"):
        run(tmp_path, "send")


def mailbox(monkeypatch: pytest.MonkeyPatch, *emails: bytes) -> list[object]:
    asked: list[object] = []

    def read(
        settings: Settings, password: str, since: dt.date, addresses: Iterable[str]
    ) -> list[bytes]:
        asked.append((since, set(addresses)))
        return list(emails)

    monkeypatch.setattr(mail, "read_answers", read)
    return asked


def test_replies_looks_nowhere_before_anything_was_sent(
    data: Path, server: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = mailbox(monkeypatch)
    run(data, "replies")
    assert asked == []


def test_replies_reads_sorts_and_counts(
    data: Path,
    server: FakeServer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run(data, "send", "--now")
    raw = email("What does it cost?", From="clubs@chess.example")
    asked = mailbox(monkeypatch, raw)
    claude = FakeClaude(final(sorted_as(Kind.QUESTION, "cost")))
    monkeypatch.setattr("anthropic.Anthropic", lambda max_retries: claude.client)
    capsys.readouterr()
    run(data, "replies", "--ask-claude")
    assert asked == [(dt.date(2027, 1, 5), {"clubs@chess.example"})]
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
    data: Path, server: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(data, "send", "--now")
    mailbox(monkeypatch, email("What does it cost?", From="clubs@chess.example"))
    monkeypatch.setattr("anthropic.Anthropic", None)
    run(data, "replies")
    with open_store(data) as store:
        assert store.spent() == 0
        assert store.replies()[0].kind is Kind.UNSORTED


def test_replies_says_when_the_mailbox_cannot_be_read(
    data: Path, server: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(data, "send", "--now")

    def refuse(*args: object) -> list[bytes]:
        raise mail.READ_ERROR("bad login")

    monkeypatch.setattr(mail, "read_answers", refuse)
    with pytest.raises(SystemExit, match="couldn't read the mailbox: bad login"):
        run(data, "replies")


def test_asks_for_the_password_when_it_is_not_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(mail.PASSWORD_VARIABLE, raising=False)
    monkeypatch.setattr("getpass.getpass", lambda prompt: "typed")
    assert cli._password() == "typed"
