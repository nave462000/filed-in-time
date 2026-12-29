from __future__ import annotations

import datetime as dt
import imaplib
import re
import smtplib
import urllib.parse
from email import message_from_bytes
from email.policy import default
from pathlib import Path

import pytest
from conftest import MailServers
from test_store import DRAFT

from filed_in_time import mail
from filed_in_time.mail import MailError, RefusedError, Settings, SmtpMailer
from filed_in_time.messages import Sender

SENDER = Sender("Pat Example", "1 Example Street, Springfield")
SETTINGS = Settings(
    from_address="hello@project.example",
    smtp_host="localhost",
    smtp_port=465,
    user="hello@project.example",
    imap_host="localhost",
    enabled=True,
)
TOML = """
from_address = "hello@project.example"
smtp_host = "localhost"
smtp_port = 465
user = "hello@project.example"
imap_host = "localhost"
"""


def test_sending_is_off_unless_the_owner_turns_it_on(tmp_path: Path) -> None:
    (tmp_path / "mail.toml").write_text(TOML)
    assert mail.load_settings(tmp_path).enabled is False


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("smtp_port = 465", "smtp_port = 25", "encrypt"),
        ('"hello@project.example"\nsmtp', '"a@b.example, c@d.example"\nsmtp', "one complete"),
        ('smtp_host = "localhost"', "", "smtp_host"),
        ('imap_host = "localhost"', "", "nobody would see a request to stop"),
        ("smtp_port = 465", "smtp_port = 465\npassword = 'x'", "password"),
        ("smtp_port = 465", 'smtp_port = 465\nenabled = "false"', "without quotes"),
        ("smtp_port = 465", 'smtp_port = 465\ndaily_limit = "20"', "without quotes"),
        ("smtp_port = 465", "smtp_port = 465\ndaily_limit = true", "whole number"),
        ("smtp_port = 465", 'smtp_port = 465\nskip_folders = "Board"', "must be a list"),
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
    unsubscribe = urllib.parse.unquote(email["List-Unsubscribe"])
    assert unsubscribe == f"<mailto:hello@project.example?subject=stop {message_id.strip('<>')}>"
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


RAW = b"Subject: Hi\r\n\r\nHello.\r\n.Dots stay\r\n"


def hand_over(settings: Settings = SETTINGS) -> None:
    with SmtpMailer(settings, "secret") as mailer:
        mailer.send("clubs@chess.example", RAW)


def test_hands_over_exactly_what_was_prepared(servers: MailServers) -> None:
    hand_over()
    assert servers.smtp.delivered == [("clubs@chess.example", RAW)]


@pytest.mark.parametrize(
    ("answer", "bad_address"),
    [
        (b"550 5.1.1 <clubs@chess.example>: No such user", True),
        (b"550 5.2.1 Mailbox disabled", True),
        (b"550 No such user here", False),
        (b"553 5.7.1 <hello@project.example>: Sender address rejected", False),
        (b"550 5.1.8 Sender domain not found", False),
        (b"554 5.7.1 Relay access denied", False),
        (b"452 4.5.3 Daily limit exceeded", False),
        (b"421 4.7.0 Too many connections", False),
    ],
)
def test_only_a_clear_code_counts_against_the_address(
    servers: MailServers, answer: bytes, bad_address: bool
) -> None:
    servers.smtp.at_recipient = lambda address: answer
    with pytest.raises(RefusedError) as refused:
        hand_over()
    assert refused.value.bad_address is bad_address
    assert servers.smtp.delivered == []


def test_port_587_is_encrypted_before_anything_is_said(servers: MailServers) -> None:
    servers.smtp.starts_in_the_open = True
    hand_over(SETTINGS._replace(smtp_port=587))
    assert len(servers.smtp.delivered) == 1
    assert re.fullmatch(rb"(?i)ehlo \S+\r\n", servers.smtp.seen_in_the_open), "not the password"


def test_a_clear_no_after_the_message_is_a_refusal(servers: MailServers) -> None:
    servers.smtp.after_message = lambda address: b"554 5.7.1 This looks like spam\r\n"
    with pytest.raises(RefusedError, match="This looks like spam"):
        hand_over()


@pytest.mark.parametrize(
    "answer",
    [b"", b"25", b"\r\n", b"252 accepted\r\n", b"250-queued\r\n", b"250 " + b"x" * 9_000],
    ids=["nothing", "half", "blank", "odd", "unfinished", "endless"],
)
def test_anything_unclear_after_the_message_is_not(servers: MailServers, answer: bytes) -> None:
    """The server has the message, so it may well be delivered."""
    servers.smtp.after_message = lambda address: answer
    with pytest.raises(smtplib.SMTPException):
        hand_over()
    assert len(servers.smtp.delivered) == 1


# The mailbox

SINCE = dt.date(2027, 1, 5)
NOON = dt.datetime(2027, 1, 5, 12, tzinfo=dt.UTC)


def read(settings: Settings = SETTINGS) -> list[bytes | None]:
    return [email.raw for email in mail.read_mailbox(settings, "secret", SINCE, {})]


def test_reads_every_folder_but_drafts_and_changes_nothing(servers: MailServers) -> None:
    for number in range(5):
        servers.imap.put(b"%d" % number, NOON)
    servers.imap.put(b"spam", NOON, "Spam", "\\Junk")
    servers.imap.put(b"sorted by a rule", NOON, "Clubs/2027")
    servers.imap.put(b"unfinished", NOON, "Drafts", "\\Drafts")
    servers.imap.put(b"only a parent folder", NOON, "Top", "\\Noselect")
    assert read() == [b"0", b"1", b"2", b"3", b"4", b"spam", b"sorted by a rule"]
    opened = [line for line in servers.imap.log if line.startswith(("SELECT", "EXAMINE"))]
    folders = ('"INBOX"', '"Spam"', '"Clubs/2027"')
    assert opened == [f"EXAMINE {folder}" for folder in folders], "all read-only"
    fetches = [line for line in servers.imap.log if "FETCH" in line]
    assert all("BODY.PEEK[]" in line for line in fetches), "so nothing gets marked as read"


def test_reads_what_the_server_dates_to_the_day_before(servers: MailServers) -> None:
    """A reply on the first evening can have yesterday's date by the server's clock."""
    servers.imap.put(b"long before", NOON - dt.timedelta(days=3))
    servers.imap.put(b"that evening", NOON - dt.timedelta(days=1))
    assert read() == [b"that evening"]


def test_reads_gmails_folders_once(servers: MailServers) -> None:
    servers.imap.put(b"in the inbox", NOON)
    servers.imap.put(b"in the inbox", NOON, "[Gmail]/All Mail", "\\All")
    servers.imap.put(b"archived", NOON, "[Gmail]/All Mail", "\\All")
    servers.imap.put(b"spam", NOON, "[Gmail]/Spam", "\\Junk")
    assert read() == [b"in the inbox", b"archived", b"spam"]


def test_is_not_confused_by_news_about_other_emails(servers: MailServers) -> None:
    servers.imap.interrupts = True
    servers.imap.put(b"stop", NOON)
    assert read() == [b"stop"]


def test_one_email_the_server_will_not_give_does_not_hide_the_rest(servers: MailServers) -> None:
    servers.imap.put(b"broken", NOON)
    servers.imap.put(b"stop", NOON)
    servers.imap.withheld = {1}
    assert read() == [None, b"stop"]


@pytest.mark.parametrize("already_gone", [False, True])
def test_an_email_that_makes_the_server_hang_up_does_not_block_the_rest(
    servers: MailServers, monkeypatch: pytest.MonkeyPatch, already_gone: bool
) -> None:
    for text in (b"one", b"broken", b"stop"):
        servers.imap.put(text, NOON)
    if already_gone:
        close = imaplib.IMAP4_SSL.shutdown

        def fails(box: imaplib.IMAP4_SSL) -> None:
            close(box)
            raise OSError("bad file descriptor")

        monkeypatch.setattr(imaplib.IMAP4_SSL, "shutdown", fails)
    servers.imap.hangs_up_at = {2: 99}
    assert read() == [b"one", None, b"stop"]
    servers.imap.hangs_up_at = {2: 1}
    assert read() == [b"one", b"broken", b"stop"], "it may only have been a bad moment"


def test_a_server_that_is_gone_is_not_an_empty_mailbox(servers: MailServers) -> None:
    servers.imap.put(b"one", NOON)
    servers.imap.hangs_up_at = {1: 99}
    emails = mail.read_mailbox(SETTINGS, "secret", SINCE, {})
    servers.imap.close()
    with pytest.raises((mail.READ_ERROR, OSError)):
        list(emails)


@pytest.mark.parametrize("command", ["LIST", "EXAMINE", "SEARCH"])
def test_a_refusal_never_passes_for_an_empty_mailbox(servers: MailServers, command: str) -> None:
    """Otherwise a request to stop could go unnoticed."""
    servers.imap.refuses = command
    with pytest.raises(mail.READ_ERROR):
        read()


def fetched(servers: MailServers) -> int:
    count = sum("FETCH" in line for line in servers.imap.log)
    servers.imap.log.clear()
    return count


def test_reads_each_email_only_once(servers: MailServers) -> None:
    """Otherwise every run would take longer than the last, our own sent copies included."""
    for number in range(3):
        servers.imap.put(b"%d" % number, NOON)
    *_, last = mail.read_mailbox(SETTINGS, "secret", SINCE, {})
    assert (last.folder, last.numbering, last.number) == ('"INBOX"', "1", 3)
    fetched(servers)
    before = {last.folder: (last.numbering, last.number)}
    assert list(mail.read_mailbox(SETTINGS, "secret", SINCE, before)) == []
    servers.imap.put(b"new", NOON)
    (new,) = mail.read_mailbox(SETTINGS, "secret", SINCE, before)
    assert (new.number, new.raw) == (4, b"new")
    assert fetched(servers) == 1


@pytest.mark.parametrize("numbering", [2, None])
def test_starts_over_when_it_cannot_tell_what_it_has_read(
    servers: MailServers, numbering: int | None
) -> None:
    servers.imap.put(b"stop", NOON)
    servers.imap.numbering = numbering
    before = {'"INBOX"': ("1" if numbering else "", 1)}
    (email,) = mail.read_mailbox(SETTINGS, "secret", SINCE, before)
    assert email.raw == b"stop"


def test_names_a_folder_that_cannot_be_opened_and_lets_the_owner_skip_it(
    servers: MailServers,
) -> None:
    servers.imap.put(b"stop", NOON)
    servers.imap.put(b"theirs", NOON, "Shared/Board")
    servers.imap.closed = {"Shared/Board"}
    with pytest.raises(mail.READ_ERROR, match=r"folder Shared/Board, .* skip_folders"):
        read()
    assert read(SETTINGS._replace(skip_folders=["Shared/Board"])) == [b"stop"]


def test_understands_folder_names_with_unusual_characters() -> None:
    listing = [
        b'(\\HasNoChildren) "/" INBOX',
        b'(\\HasNoChildren) "/" "Two words"',
        (b'(\\HasNoChildren) "/" {9}', b'Say "hi"\\'),
        b"",
        None,
    ]
    assert mail._folders(listing) == ["INBOX", '"Two words"', '"Say \\"hi\\"\\\\"']
    assert mail._folders([None]) == ["INBOX"]
