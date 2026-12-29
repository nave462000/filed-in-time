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
from collections.abc import Iterable
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime, make_msgid
from pathlib import Path
from types import TracebackType
from typing import Any, NamedTuple, Protocol

from filed_in_time.messages import Sender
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
    """The mail server said no, so the message did not go out."""

    def __init__(self, code: int, text: str, about_address: bool) -> None:
        super().__init__(f"{code} {text}")
        self.about_address = about_address
        """Whether it refused this one address. If not, it's refusing us."""
        self.bad_address = about_address and code >= 500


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
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", settings.from_address, re.IGNORECASE):
        raise MailError("from_address must be one complete email address")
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
    email["List-Unsubscribe"] = f"<mailto:{settings.from_address}?subject=stop>"
    if answers:
        email["In-Reply-To"] = answers
        email["References"] = answers
    email.set_content(draft.message.body)
    # Keep each header on one line. Python would start long ones on the next, which is allowed, but
    # some mail software then loses the subject, or the Message-ID that replies are matched by.
    email.policy = SMTP.clone(max_line_length=250)
    return email


class Mailer(Protocol):
    def send(self, email: EmailMessage) -> None:
        """Hand over one email.

        Raises RefusedError if the server said no. Any other error means nobody knows whether the
        message went out.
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

    def send(self, email: EmailMessage) -> None:
        try:
            self._server.send_message(email)
        except smtplib.SMTPRecipientsRefused as error:
            code, text = next(iter(error.recipients.values()))
            raise RefusedError(code, text.decode("utf-8", "replace"), about_address=True) from error
        except smtplib.SMTPResponseException as error:
            said = error.smtp_error
            shown = said.decode("utf-8", "replace") if isinstance(said, bytes) else said
            raise RefusedError(error.smtp_code, shown, about_address=False) from error


def read_answers(
    settings: Settings, password: str, since: dt.date, addresses: Iterable[str]
) -> list[bytes]:
    """Emails that answer ours, as they arrived. Nothing else in the mailbox is opened.

    The server does the looking: for our mark in the headers or text, and for mail from the
    addresses we wrote to. The mailbox is opened read-only, so nothing gets marked as read.
    """
    if not settings.imap_host:
        raise MailError("data/mail.toml has no imap_host, so there's nowhere to look for replies")
    mark = f"{MARK}@{settings.domain}"
    searches = [f'HEADER References "{mark}"', f'HEADER In-Reply-To "{mark}"', f'TEXT "{mark}"']
    searches += [f'FROM "{address}"' for address in addresses if '"' not in address]
    found: dict[bytes, bytes] = {}
    with imaplib.IMAP4_SSL(settings.imap_host, ssl_context=ssl.create_default_context()) as box:
        box.login(settings.user, password)
        _checked(box.select("INBOX", readonly=True))
        for search in searches:
            (numbers, *_) = _checked(box.search(None, f"(SINCE {since:%d-%b-%Y} {search})"))
            for number in (numbers or b"").split():
                if number not in found:
                    (part, *_) = _checked(box.fetch(number.decode(), "(BODY.PEEK[])"))
                    found[number] = part[1] if isinstance(part, tuple) else b""
    return list(found.values())


def _checked(answer: tuple[str, list[Any]]) -> list[Any]:
    """What a mail server sent back. A refusal must never pass for an empty mailbox."""
    status, data = answer
    if status != "OK":
        raise READ_ERROR(f"the mail server said {status}: {data}")
    return data
