"""Send and read email through the owner's own provider, with ordinary SMTP and IMAP.

Nothing is sent until the owner turns it on in data/mail.toml. The password is never stored. It
comes from the FILED_IN_TIME_MAIL_PASSWORD variable, or the command asks for it.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import imaplib
import re
import smtplib
import ssl
import tomllib
import urllib.parse
from collections.abc import Iterator, Mapping, Sequence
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
    skip_folders: Sequence[str] = ()

    @property
    def domain(self) -> str:
        return self.from_address.rpartition("@")[2]

    @property
    def mailbox(self) -> str:
        return f"{self.user} at {self.imap_host}"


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
    if isinstance(settings.skip_folders, str):
        raise MailError('skip_folders must be a list, such as ["Shared/Board"]')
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

    folder: str
    numbering: str
    """Changes if the server starts to number the folder's emails anew."""
    number: int
    """Higher for each email that's added to the folder."""
    raw: bytes | None
    """The email as it came, or None if the server refused to give it."""


MOST_BYTES = 50_000_000
"""How much of one email is fetched. If there's more, the review page says so."""


def read_mailbox(
    settings: Settings, password: str, since: dt.date, read_to: Mapping[str, tuple[str, int]]
) -> Iterator[Arrived]:
    """Everything that has come in since a day and hasn't been read before, one at a time.

    That goes for every folder, because no search can be trusted to find every request to stop:
    people write from other addresses, in new threads, and mail programs move things. So it has to
    be a mailbox that's only for this. Nothing in it changes, not even what counts as read.

    `read_to` gives the numbering and the last number that each folder was read to.
    """
    # The server goes by the day in its own time zone, which can be a day before ours.
    first_day = f"{since - dt.timedelta(days=2):%d-%b-%Y}"
    with _Mailbox(settings, password) as mailbox:
        for folder in _folders(mailbox.listing(), settings.skip_folders):
            numbering = mailbox.open(folder)
            before, last = read_to.get(folder, ("", 0))
            if not numbering or numbering != before:
                last = 0
            for number in mailbox.numbers(last, first_day):
                yield Arrived(folder, numbering, number, mailbox.fetch(number))


class _Mailbox:
    """A connection to the owner's mailbox. Always encrypted, and it never changes anything."""

    def __init__(self, settings: Settings, password: str) -> None:
        self._settings = settings
        self._password = password
        self._folder = ""

    def __enter__(self) -> _Mailbox:
        self._connect()
        return self

    def __exit__(self, *error: object) -> None:
        with contextlib.suppress(READ_ERROR, OSError):
            self._box.logout()

    def _connect(self) -> None:
        context = ssl.create_default_context()
        host = self._settings.imap_host
        self._box = imaplib.IMAP4_SSL(host, ssl_context=context, timeout=_TIMEOUT)
        try:
            self._box.login(self._settings.user, self._password)
        except (READ_ERROR, OSError):
            self._hang_up()
            raise

    def _hang_up(self) -> None:
        with contextlib.suppress(OSError):  # The connection may be gone already.
            self._box.shutdown()

    def listing(self) -> list[Any]:
        return _checked(self._box.list())

    def open(self, folder: str) -> str:
        """Open a folder, so that nothing in it can change. Returns its numbering."""
        status, data = self._box.select(folder, readonly=True)
        if status != "OK":
            raise READ_ERROR(
                f"it wouldn't open the folder {plain_name(folder)}, and said {data}. If no email "
                "to you can end up there, add it to skip_folders in data/mail.toml"
            )
        self._folder = folder
        _, numbering = self._box.response("UIDVALIDITY")
        return numbering[0].decode() if numbering and numbering[0] else ""

    def numbers(self, last: int, first_day: str) -> list[int]:
        """The numbers of all emails after the last one that was read, in order."""
        lines = _checked(self._box.uid("SEARCH", f"UID {last + 1}:*", "SINCE", first_day))
        numbers = map(int, b" ".join(filter(None, lines)).split())
        # A range up to * always has the last email in it, even one that was read before.
        return sorted(number for number in numbers if number > last)

    def fetch(self, number: int) -> bytes | None:
        """One email, or None if the server won't hand it over.

        A broken one can make a server hang up. If that happens twice in a row, it's passed over
        too. Otherwise nothing after it would ever be read.
        """
        for _ in range(2):
            try:
                part = f"(BODY.PEEK[]<0.{MOST_BYTES}>)"
                status, answer = self._box.uid("FETCH", str(number), part)
            except (READ_ERROR, OSError):
                self._hang_up()
                self._connect()  # If the server is gone altogether, this fails, and reading stops.
                self.open(self._folder)
                continue
            # The answer can hold news about other emails too. Only text comes in a pair.
            raw = next((item[1] for item in answer if isinstance(item, tuple)), None)
            return raw if status == "OK" else None
        return None


def _folders(listing: list[Any], skip_names: Sequence[str] = ()) -> list[str]:
    r"""The folders to read, from lines like (\HasNoChildren \Junk) "/" "Spam".

    Sent mail is read as well, because it can show that a message that was cut off did go out.
    """
    lines = [re.fullmatch(r'\(([^)]*)\) (?:"[^"]*"|NIL) (.+)', _listed(line)) for line in listing]
    flags = {line[2]: set(line[1].lower().split()) for line in lines if line}
    skip = {r"\noselect", r"\nonexistent", r"\drafts"}
    wanted = {
        name: marks
        for name, marks in flags.items()
        if not marks & skip and plain_name(name) not in skip_names
    }
    # Gmail shows every email but spam and trash under All Mail, so the rest would be repeats.
    everything = [name for name, marks in wanted.items() if r"\all" in marks]
    if everything:
        apart = [name for name, marks in wanted.items() if marks & {r"\junk", r"\trash"}]
        return everything + apart
    return list(wanted) or ["INBOX"]


def plain_name(folder: str) -> str:
    """A folder's name as a person would write it."""
    if folder.startswith('"'):
        folder = re.sub(r"\\(.)", r"\1", folder[1:-1])
    return folder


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
