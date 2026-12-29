"""Send and read email through the owner's own provider, with ordinary SMTP and IMAP.

Nothing is sent until the owner turns it on in data/mail.toml. The password is never stored. It
comes from the FILED_IN_TIME_MAIL_PASSWORD variable, or the command asks for it.
"""

from __future__ import annotations

import datetime as dt
import imaplib
import re
import smtplib
import ssl
import tomllib
import urllib.parse
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime, make_msgid
from pathlib import Path
from types import TracebackType
from typing import Any, NamedTuple, Protocol

from filed_in_time.messages import Sender, is_email_address
from filed_in_time.store import Draft

PASSWORD_VARIABLE = "FILED_IN_TIME_MAIL_PASSWORD"  # noqa: S105
MARK = "filed-in-time"
"""Part of every Message-ID we send, so answers to our messages can be recognized."""

READ_ERROR = imaplib.IMAP4.error
"""What the mail server's refusals look like while reading."""

_TIMEOUT = 30


class MailError(Exception):
    """The mail settings are missing or unsafe."""


class RefusedError(Exception):
    """The mail server clearly said no, so the message did not go out."""

    def __init__(self, said: str) -> None:
        super().__init__(said)
        self.bad_address = _NO_SUCH_ADDRESS.match(said) is not None
        """Whether the address itself is the problem. If not, the server is refusing us."""


_NO_SUCH_ADDRESS = re.compile(r"5\d\d\s+5\.(1\.(1|2|3|6|10)|2\.1)\b")
"""The codes for an address that doesn't exist or is closed (RFC 3463). Anything vaguer may be about
our own settings or limits, and mustn't count against the person we're writing to."""


class Settings(NamedTuple):
    from_address: str
    smtp_host: str
    smtp_port: int
    user: str
    imap_host: str = ""
    enabled: bool = False
    daily_limit: int = 20

    @property
    def domain(self) -> str:
        return self.from_address.rpartition("@")[2]


def load_settings(data_dir: Path) -> Settings:
    path = data_dir / "mail.toml"
    if not path.exists():
        raise MailError(f"{path} doesn't exist. docs/sending.md explains what goes in it")
    try:
        settings = Settings(**tomllib.loads(path.read_text("utf-8")))
    except (TypeError, tomllib.TOMLDecodeError) as error:
        raise MailError(f"{path}: {error}") from None
    if settings.smtp_port not in (465, 587):
        raise MailError("smtp_port must be 465 or 587, the ones that encrypt the connection")
    if not is_email_address(settings.from_address):
        raise MailError("from_address must be one complete email address")
    if not isinstance(settings.enabled, bool):
        # In quotes, "false" would count as true.
        raise MailError("enabled must be true or false, without quotes")
    if type(settings.daily_limit) is not int:
        raise MailError("daily_limit must be a whole number, without quotes")
    if not settings.imap_host:
        raise MailError("imap_host is missing. Without it, nobody would see a request to stop")
    return settings


_OFFICIAL = re.compile(
    r"\birs\b|\bgov\b|government|internal revenue|treasury|"
    r"\btax (agency|authority|department|office|service)\b",
    re.IGNORECASE,
)


def check_identity(sender: Sender, settings: Settings) -> None:
    """Refuse a name or address that could pass for the IRS.

    Misusing its name is against the law whatever the message goes on to say (31 U.S.C. 333).
    """
    words = re.sub(r"[^a-z0-9]+", " ", f"{sender.name} | {settings.from_address}".lower())
    if _OFFICIAL.search(words):
        raise MailError(
            f'"{sender.name}" at {settings.from_address} could look like a government office'
        )


def new_message_id(settings: Settings) -> str:
    return make_msgid(idstring=MARK, domain=settings.domain)


def compose(
    draft: Draft, sender: Sender, settings: Settings, message_id: str, answers: str = ""
) -> EmailMessage:
    """The email itself: the approved text and nothing else, to the approved address alone.

    Plain text, with no images, tracking or attachments. `answers` is the Message-ID of the email
    this one replies to.
    """
    email = EmailMessage(policy=SMTP)
    email["From"] = Address(f"{sender.name}, Filed in Time", addr_spec=settings.from_address)
    email["To"] = Address(addr_spec=draft.address)
    email["Subject"] = draft.message.subject
    email["Date"] = format_datetime(dt.datetime.now(tz=dt.UTC))
    email["Message-ID"] = message_id
    # The Unsubscribe button in a mail program sends a new email with this subject. The ID says
    # which message it's about, even if that was forwarded to someone we don't know.
    subject = urllib.parse.quote(f"stop {message_id.strip('<>')}")
    email["List-Unsubscribe"] = f"<mailto:{settings.from_address}?subject={subject}>"
    if answers:
        email["In-Reply-To"] = answers
        email["References"] = answers
    email.set_content(draft.message.body, cte="quoted-printable")
    # Keep each header on one line. Python would start long ones on the next, which is allowed, but
    # some mail software then loses the subject, or the Message-ID that replies are matched by.
    email.policy = SMTP.clone(max_line_length=250)
    return email


class Mailer(Protocol):
    def send(self, address: str, email: bytes) -> None:
        """Hand over one email for one address.

        Raises RefusedError if the server clearly said no. Any other error means nobody knows
        whether the message went out.
        """


class SmtpMailer:
    """A connection to the owner's mail server. Always encrypted."""

    def __init__(self, settings: Settings, password: str) -> None:
        self._settings = settings
        self._password = password

    def __enter__(self) -> SmtpMailer:
        host, port = self._settings.smtp_host, self._settings.smtp_port
        context = ssl.create_default_context()
        if port == 465:
            self._server: smtplib.SMTP = smtplib.SMTP_SSL(
                host, port, timeout=_TIMEOUT, context=context
            )
        else:
            self._server = smtplib.SMTP(host, port, timeout=_TIMEOUT)
            self._server.starttls(context=context)
        self._server.login(self._settings.user, self._password)
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self._server.close()

    def send(self, address: str, email: bytes) -> None:
        try:
            self._server.sendmail(self._settings.from_address, [address], email)
        except smtplib.SMTPRecipientsRefused as error:
            code, text = error.recipients[address]
            raise RefusedError(_said(code, text)) from error
        except (smtplib.SMTPSenderRefused, smtplib.SMTPDataError) as error:
            # Once a server has the whole message, only a clear no means it didn't take it.
            if isinstance(error, smtplib.SMTPDataError) and not 400 <= error.smtp_code < 600:
                raise
            raise RefusedError(_said(error.smtp_code, error.smtp_error)) from error


def _said(code: int, text: bytes | str) -> str:
    shown = text.decode("utf-8", "replace") if isinstance(text, bytes) else text
    return f"{code} {' '.join(shown.split())}"


class Arrived(NamedTuple):
    """An email in the mailbox."""

    place: str
    """Which one it is, for one the server won't hand over."""
    raw: bytes | None
    """The email as it came, or None if the server refused to give it."""


_MOST_EMAILS = 3_000
_MOST_BYTES = 1_000_000


def read_mailbox(settings: Settings, password: str, since: dt.date) -> list[Arrived]:
    """Everything that has come in since a day, whatever folder it ended up in.

    All of it, because no search can be trusted to find every request to stop: people write from
    other addresses, in new threads, and mail programs move things. That's why the mailbox has to
    be one that's only for this. Folders are opened read-only, so nothing gets marked as read.
    """
    # The server goes by the day in its own time zone, which can be a day before ours.
    first_day = f"{since - dt.timedelta(days=2):%d-%b-%Y}"
    context = ssl.create_default_context()
    found: list[Arrived] = []
    with imaplib.IMAP4_SSL(settings.imap_host, ssl_context=context, timeout=_TIMEOUT) as box:
        box.login(settings.user, password)
        for folder in _folders(_checked(box.list())):
            _checked(box.select(folder, readonly=True))
            lines = _checked(box.uid("SEARCH", "SINCE", first_day))
            numbers = b" ".join(filter(None, lines)).split()
            if len(found) + len(numbers) > _MOST_EMAILS:
                raise MailError(
                    f"{settings.user} has more than {_MOST_EMAILS:,} emails since {first_day}. "
                    "Use a mailbox that's only for this project"
                )
            for number in map(bytes.decode, numbers):
                part = f"(BODY.PEEK[]<0.{_MOST_BYTES}>)"
                status, answer = box.uid("FETCH", number, part)
                # The answer can hold news about other emails too. Only text comes in a pair.
                raw = next((item[1] for item in answer if isinstance(item, tuple)), None)
                found.append(Arrived(f"{folder} {number}", raw if status == "OK" else None))
    return found


def _folders(listing: list[Any]) -> list[str]:
    r"""The folders to read, from lines like (\HasNoChildren \Junk) "/" "Spam".

    Sent mail is read as well, because it can show that a message that was cut off did go out.
    """
    lines = [re.fullmatch(r'\(([^)]*)\) (?:"[^"]*"|NIL) (.+)', _listed(line)) for line in listing]
    flags = {line[2]: set(line[1].lower().split()) for line in lines if line}
    skip = {r"\noselect", r"\nonexistent", r"\drafts"}
    wanted = {name: marks for name, marks in flags.items() if not marks & skip}
    # Gmail shows every email but spam and trash under All Mail, so the rest would be repeats.
    everything = [name for name, marks in wanted.items() if r"\all" in marks]
    if everything:
        apart = [name for name, marks in wanted.items() if marks & {r"\junk", r"\trash"}]
        return everything + apart
    return list(wanted) or ["INBOX"]


def _listed(line: Any) -> str:
    """One line of the listing as text. A name with unusual characters comes separately."""
    if isinstance(line, tuple):
        head, name = (piece.decode("ascii", "replace") for piece in line)
        escaped = name.replace("\\", "\\\\").replace('"', '\\"')
        return re.sub(r"\{\d+\}$", "", head) + f'"{escaped}"'
    return line.decode("ascii", "replace") if isinstance(line, bytes) else ""


def _checked(answer: tuple[str, list[Any]]) -> list[Any]:
    """What a mail server sent back. A refusal must never pass for an empty mailbox."""
    status, data = answer
    if status != "OK":
        raise READ_ERROR(f"the mail server said {status}: {data}")
    return data
