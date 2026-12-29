from __future__ import annotations

import datetime as dt
import smtplib
from email import message_from_bytes
from email.policy import default
from pathlib import Path
from typing import Any

import pytest
from test_store import DRAFT

from filed_in_time import mail
from filed_in_time.mail import MailError, RefusedError, Settings, SmtpMailer
from filed_in_time.messages import Sender

SENDER = Sender("Pat Example", "1 Example Street, Springfield")
SETTINGS = Settings(
    from_address="hello@project.example",
    smtp_host="smtp.project.example",
    smtp_port=465,
    user="hello@project.example",
    imap_host="imap.project.example",
    enabled=True,
)
TOML = """
from_address = "hello@project.example"
smtp_host = "smtp.project.example"
smtp_port = 465
user = "hello@project.example"
"""


def test_sending_is_off_unless_the_owner_turns_it_on(tmp_path: Path) -> None:
    (tmp_path / "mail.toml").write_text(TOML)
    assert mail.load_settings(tmp_path).enabled is False


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("smtp_port = 465", "smtp_port = 25", "encrypt"),
        ('"hello@project.example"\nsmtp', '"a@b.example, c@d.example"\nsmtp', "one complete"),
        ('smtp_host = "smtp.project.example"', "", "smtp_host"),
        ("smtp_port = 465", "smtp_port = 465\npassword = 'x'", "password"),
    ],
)
def test_unsafe_or_incomplete_settings_are_refused(
    tmp_path: Path, old: str, new: str, reason: str
) -> None:
    assert old in TOML
    (tmp_path / "mail.toml").write_text(TOML.replace(old, new))
    with pytest.raises(MailError, match=reason):
        mail.load_settings(tmp_path)


def test_no_settings_at_all_says_where_to_look(tmp_path: Path) -> None:
    with pytest.raises(MailError, match=r"docs/sending\.md"):
        mail.load_settings(tmp_path)


@pytest.mark.parametrize(
    ("name", "address"),
    [
        ("IRS Notices", "hello@project.example"),
        ("Internal Revenue Help", "hello@project.example"),
        ("Pat Example", "help@irs-notice.example"),
        ("Pat Example", "hello@example.gov"),
        ("US Treasury", "hello@project.example"),
        ("Tax Department", "hello@project.example"),
    ],
)
def test_refuses_an_identity_that_could_pass_for_the_government(name: str, address: str) -> None:
    with pytest.raises(MailError, match="government office"):
        mail.check_identity(Sender(name, ""), SETTINGS._replace(from_address=address))


@pytest.mark.parametrize("name", ["Pat Example", "Iris Firs", "Governor's Lane Volunteers"])
def test_allows_an_ordinary_identity(name: str) -> None:
    mail.check_identity(Sender(name, ""), SETTINGS)


def test_the_email_is_the_approved_text_and_nothing_else() -> None:
    message_id = mail.new_message_id(SETTINGS)
    body = DRAFT.message.body.replace("Hello,", "Hola, Señora Peña:")
    draft = DRAFT._replace(message=DRAFT.message._replace(body=body))
    raw = mail.compose(draft, SENDER, SETTINGS, message_id).as_bytes()
    email = message_from_bytes(raw, policy=default)
    assert email["To"] == "clubs@chess.example"
    assert (email["Cc"], email["Bcc"]) == (None, None)
    assert email["From"] == '"Pat Example, Filed in Time" <hello@project.example>'
    assert email["Subject"] == DRAFT.message.subject
    assert email["List-Unsubscribe"] == "<mailto:hello@project.example?subject=stop>"
    assert mail.MARK in email["Message-ID"]
    assert f"\r\nSubject: {DRAFT.message.subject}\r\n".encode() in raw, "on one line"
    assert f"\r\nMessage-ID: {message_id}\r\n".encode() in raw
    assert max(map(len, raw.split(b"\r\n\r\n", 1)[1].splitlines())) <= 78
    assert email.get_content_type() == "text/plain"
    assert not email.is_multipart(), "no attachments, images or tracking"
    assert email.get_content().replace("\r\n", "\n") == body


def test_a_name_from_the_web_cannot_add_a_header() -> None:
    sneaky = DRAFT._replace(message=DRAFT.message._replace(subject="Hi\nBcc: x@evil.example"))
    with pytest.raises(ValueError, match=r"linefeed|newline|header"):
        mail.compose(sneaky, SENDER, SETTINGS, "<1@project.example>")


class FakeServer:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    def send_message(self, email: Any) -> None:
        if self.error:
            raise self.error


@pytest.mark.parametrize(
    ("error", "about_address", "bad_address"),
    [
        (smtplib.SMTPRecipientsRefused({"x": (550, b"No such user")}), True, True),
        (smtplib.SMTPRecipientsRefused({"x": (450, b"Try later")}), True, False),
        (smtplib.SMTPSenderRefused(550, b"Not allowed", "me"), False, False),
        (smtplib.SMTPDataError(554, b"Quota exceeded"), False, False),
    ],
)
def test_tells_a_bad_address_from_a_server_refusing_us(
    error: Exception, about_address: bool, bad_address: bool
) -> None:
    mailer = SmtpMailer(SETTINGS, "secret")
    mailer._server = FakeServer(error)  # type: ignore[assignment]
    with pytest.raises(RefusedError) as refused:
        mailer.send(mail.compose(DRAFT, SENDER, SETTINGS, "<1@project.example>"))
    assert (refused.value.about_address, refused.value.bad_address) == (about_address, bad_address)


def test_a_broken_connection_is_not_a_refusal() -> None:
    mailer = SmtpMailer(SETTINGS, "secret")
    mailer._server = FakeServer(smtplib.SMTPServerDisconnected("gone"))  # type: ignore[assignment]
    with pytest.raises(smtplib.SMTPServerDisconnected):
        mailer.send(mail.compose(DRAFT, SENDER, SETTINGS, "<1@project.example>"))


class FakeMailbox:
    """An IMAP server that records what it was asked."""

    def __init__(self, refuses: str = "") -> None:
        self.log: list[str] = []
        self._refuses = refuses

    def _status(self, command: str) -> str:
        return "NO" if command == self._refuses else "OK"

    def __call__(self, host: str, ssl_context: object) -> FakeMailbox:
        return self

    def __enter__(self) -> FakeMailbox:
        return self

    def __exit__(self, *args: object) -> None:
        pass

    def login(self, user: str, password: str) -> None:
        pass

    def select(self, folder: str, readonly: bool) -> tuple[str, list[bytes]]:
        self.log.append(f"select {folder} readonly={readonly}")
        return self._status("select"), [b""]

    def search(self, charset: None, criteria: str) -> tuple[str, list[bytes]]:
        self.log.append(criteria)
        found = "clubs@chess.example" in criteria or "References" in criteria
        return self._status("search"), [b"7" if found else b""]

    def fetch(self, number: str, parts: str) -> tuple[str, list[tuple[bytes, bytes]]]:
        self.log.append(f"fetch {number} {parts}")
        return self._status("fetch"), [(b"7", b"raw email")]


@pytest.mark.parametrize("command", ["select", "search", "fetch"])
def test_a_refusal_never_passes_for_an_empty_mailbox(
    monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    """Otherwise a request to stop could go unnoticed."""
    monkeypatch.setattr("filed_in_time.mail.imaplib.IMAP4_SSL", FakeMailbox(refuses=command))
    with pytest.raises(mail.READ_ERROR, match="the mail server said NO"):
        mail.read_answers(SETTINGS, "secret", dt.date(2027, 1, 5), ["clubs@chess.example"])


def test_reads_only_answers_to_us_and_changes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    mailbox = FakeMailbox()
    monkeypatch.setattr("filed_in_time.mail.imaplib.IMAP4_SSL", mailbox)
    found = mail.read_answers(SETTINGS, "secret", dt.date(2027, 1, 5), ["clubs@chess.example"])
    assert found == [b"raw email"], "found by two searches, read once"
    assert mailbox.log[0] == "select INBOX readonly=True"
    assert [line for line in mailbox.log if line.startswith("fetch")] == ["fetch 7 (BODY.PEEK[])"]
    searches = [line for line in mailbox.log if line.startswith("(")]
    assert all("SINCE 05-Jan-2027" in search for search in searches)
    assert all("filed-in-time@project.example" in s or "clubs@chess" in s for s in searches)
