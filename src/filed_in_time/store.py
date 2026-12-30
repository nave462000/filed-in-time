"""The private database: drafts and the evidence behind them, research, spending and approvals.

It lives in the data folder, which git ignores. The rules about approval are enforced here, so they
hold whatever page or command is asking.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from enum import StrEnum
from pathlib import Path
from typing import Any, NamedTuple

from filed_in_time import messages
from filed_in_time.claude import MODEL, Reply
from filed_in_time.deadlines import Month
from filed_in_time.messages import Message, Sender
from filed_in_time.research import Target, claims
from filed_in_time.risk import Status

_STEPS = (
    """
CREATE TABLE drafts (
    id           INTEGER PRIMARY KEY,
    key          TEXT NOT NULL UNIQUE,  -- "parent:0042" or "group:000000001"
    organization TEXT NOT NULL,
    recipient    TEXT NOT NULL,         -- who it's for, such as "Legal Office"
    channel      TEXT NOT NULL CHECK (channel IN ('email', 'web form')),
    address      TEXT NOT NULL,         -- the exact email address or form it goes to
    subject      TEXT NOT NULL,
    body         TEXT NOT NULL,
    as_of        TEXT NOT NULL,         -- the date of the IRS files behind it
    due          TEXT NOT NULL,         -- the first deadline it's about
    edited       INTEGER NOT NULL DEFAULT 0
) STRICT;

CREATE TABLE evidence (
    id         INTEGER PRIMARY KEY,
    draft_id   INTEGER NOT NULL REFERENCES drafts (id) ON DELETE CASCADE,
    claim      TEXT NOT NULL,
    source_url TEXT NOT NULL,
    checked_on TEXT NOT NULL,
    quote      TEXT NOT NULL,
    dated      TEXT NOT NULL,           -- when the page shows this was true, if it says
    page_check TEXT NOT NULL            -- what plain code found when it opened the page
) STRICT;

CREATE TABLE decisions (                -- what the owner decided, oldest first
    id          INTEGER PRIMARY KEY,
    draft_key   TEXT NOT NULL,
    verdict     TEXT NOT NULL CHECK (verdict IN ('approved', 'rejected')),
    fingerprint TEXT NOT NULL,          -- of the exact text and recipient decided on
    reason      TEXT NOT NULL,
    decided_at  TEXT NOT NULL
) STRICT;
CREATE TRIGGER decisions_never_change BEFORE UPDATE ON decisions
    BEGIN SELECT RAISE(ABORT, 'a decision can''t be changed, only followed by another'); END;
CREATE TRIGGER decisions_are_never_deleted BEFORE DELETE ON decisions
    BEGIN SELECT RAISE(ABORT, 'a decision can''t be deleted'); END;

CREATE TABLE sample (                   -- groups drawn for contact research
    ein      TEXT PRIMARY KEY,
    position INTEGER NOT NULL,          -- the order they were drawn in
    target   TEXT NOT NULL              -- JSON, from the IRS files
) STRICT;

CREATE TABLE calls (                    -- every call to Claude, whether or not it worked
    id          INTEGER PRIMARY KEY,
    ein         TEXT NOT NULL REFERENCES sample (ein),
    called_at   TEXT NOT NULL,
    model       TEXT NOT NULL,
    stop_reason TEXT NOT NULL,
    usage       TEXT NOT NULL,          -- JSON
    cost_usd    REAL NOT NULL,
    request_id  TEXT NOT NULL
) STRICT;

CREATE TABLE findings (                 -- the latest usable answer for each group
    ein         TEXT PRIMARY KEY REFERENCES sample (ein),
    answer      TEXT NOT NULL,          -- JSON, in research.ANSWER_FORMAT
    page_checks TEXT NOT NULL,          -- JSON, one result for each claim, in order
    found_at    TEXT NOT NULL
) STRICT;

CREATE TABLE hand_checks (              -- a person's verdict after reading the sources
    ein        TEXT PRIMARY KEY REFERENCES findings (ein) ON DELETE CASCADE,
    same_group TEXT NOT NULL CHECK (same_group IN ('yes', 'no', 'unsure')),
    usable     TEXT NOT NULL CHECK (usable IN ('yes', 'no', 'unsure')),
    note       TEXT NOT NULL,
    checked_on TEXT NOT NULL
) STRICT;
""",
    """
-- Goes up with every change to a draft. A decision counts only for the revision it was made on, so
-- an approval that an edit cancelled can't come back when the old text does.
ALTER TABLE drafts ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
ALTER TABLE decisions ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;

CREATE TABLE subjects (                 -- the groups each draft is about, as it describes them
    draft_key  TEXT NOT NULL,
    ein        TEXT NOT NULL,
    last_filed TEXT NOT NULL,           -- YYYY-MM
    PRIMARY KEY (draft_key, ein)
) STRICT;

CREATE TABLE standings (                -- where those groups stand in the newest IRS files
    ein        TEXT PRIMARY KEY,
    status     TEXT NOT NULL,
    last_filed TEXT,                    -- YYYY-MM, or null if the files don't have the group
    as_of      TEXT NOT NULL,           -- the older of the two files' dates
    is_parent  INTEGER NOT NULL,
    files      TEXT NOT NULL            -- the dates of all the files this comes from
) STRICT;

CREATE TABLE sends (                    -- every message that went out, or may have
    id           INTEGER PRIMARY KEY,
    draft_key    TEXT NOT NULL,
    organization TEXT NOT NULL,         -- the key without ":reminder"
    address      TEXT NOT NULL,
    address_key  TEXT NOT NULL,         -- the same, as messages.same_address writes it
    fingerprint  TEXT NOT NULL,
    message_id   TEXT NOT NULL UNIQUE,
    method       TEXT NOT NULL CHECK (method IN ('email', 'by hand')),
    state        TEXT NOT NULL CHECK (state IN ('started', 'sent', 'refused')),
    note         TEXT NOT NULL,
    started_at   TEXT NOT NULL,
    day          TEXT NOT NULL          -- the same moment as a date on this computer's calendar
) STRICT;
CREATE UNIQUE INDEX nothing_is_sent_twice ON sends (draft_key) WHERE state != 'refused';
CREATE INDEX sends_by_address ON sends (address_key);
CREATE TRIGGER sends_are_never_deleted BEFORE DELETE ON sends
    BEGIN SELECT RAISE(ABORT, 'the record of a message can''t be deleted'); END;
-- Except that a copy in the mailbox can prove that a message did go out.
CREATE TRIGGER a_finished_send_never_changes BEFORE UPDATE ON sends
    WHEN NOT (OLD.state = 'started' OR (OLD.state = 'refused' AND NEW.state = 'sent'))
    BEGIN SELECT RAISE(ABORT, 'the record of a finished message can''t be changed'); END;

CREATE TRIGGER what_was_sent_never_changes BEFORE UPDATE OF address, subject, body ON drafts
    WHEN EXISTS (SELECT 1 FROM sends WHERE draft_key = OLD.key AND state != 'refused')
    BEGIN SELECT RAISE(ABORT, 'this has gone out, so its text is kept as it was'); END;
CREATE TRIGGER what_was_sent_is_never_deleted BEFORE DELETE ON drafts
    WHEN EXISTS (SELECT 1 FROM sends WHERE draft_key = OLD.key AND state != 'refused')
    BEGIN SELECT RAISE(ABORT, 'this has gone out, so its text is kept as it was'); END;

-- Everything that comes back. A request to stop and a failed delivery keep us from writing again
-- just by being here. There's no second list that could disagree, and the owner can see each one.
CREATE TABLE replies (
    id             INTEGER PRIMARY KEY,
    message_id     TEXT NOT NULL,       -- the reply's own. Strangers choose these, so not unique
    organization   TEXT NOT NULL,       -- blank until someone says who it's about
    from_address   TEXT NOT NULL,
    failed_address TEXT NOT NULL,       -- which of ours a failed delivery was for, if it says
    received_at    TEXT NOT NULL,
    subject        TEXT NOT NULL,
    body           TEXT NOT NULL,
    kind           TEXT NOT NULL,
    summary        TEXT NOT NULL,
    done           INTEGER NOT NULL DEFAULT 0
) STRICT;
CREATE INDEX replies_by_message_id ON replies (message_id);

CREATE TABLE folders (                  -- how far each folder of the mailbox has been read
    mailbox   TEXT NOT NULL,
    folder    TEXT NOT NULL,
    numbering TEXT NOT NULL,            -- changes if the server starts to number emails anew
    last_read INTEGER NOT NULL,
    PRIMARY KEY (mailbox, folder)
) STRICT;

-- Sorting replies costs money too, so a call no longer has to be about a group in the sample.
CREATE TABLE every_call (
    id          INTEGER PRIMARY KEY,
    about       TEXT NOT NULL,
    called_at   TEXT NOT NULL,
    model       TEXT NOT NULL,
    stop_reason TEXT NOT NULL,
    usage       TEXT NOT NULL,          -- JSON
    cost_usd    REAL NOT NULL,
    request_id  TEXT NOT NULL
) STRICT;
INSERT INTO every_call SELECT * FROM calls;
DROP TABLE calls;
ALTER TABLE every_call RENAME TO calls;
""",
    """
CREATE TABLE draw (                     -- which half of the test each group is in
    ein        TEXT PRIMARY KEY,
    half       TEXT NOT NULL CHECK (half IN ('February', 'April')),
    last_filed TEXT NOT NULL,           -- YYYY-MM
    address    TEXT NOT NULL,           -- as messages.same_address writes it
    drawn_at   TEXT NOT NULL
) STRICT;
CREATE TRIGGER the_draw_never_changes BEFORE UPDATE ON draw
    BEGIN SELECT RAISE(ABORT, 'the draw happens once'); END;
CREATE TRIGGER the_draw_is_never_deleted BEFORE DELETE ON draw
    BEGIN SELECT RAISE(ABORT, 'the draw happens once'); END;

CREATE TABLE results (                  -- who had filed before the April half heard
    ein         TEXT PRIMARY KEY REFERENCES draw (ein),
    filed       INTEGER NOT NULL,
    as_of       TEXT NOT NULL,
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TRIGGER the_result_never_changes BEFORE UPDATE ON results
    BEGIN SELECT RAISE(ABORT, 'the result is recorded once'); END;
CREATE TRIGGER the_result_is_never_deleted BEFORE DELETE ON results
    BEGIN SELECT RAISE(ABORT, 'the result is recorded once'); END;
""",
    """
-- A finding no longer has to be about a group in the random sample. It can come from the group's
-- own website, too.
CREATE TABLE every_finding (
    ein         TEXT PRIMARY KEY,
    source      TEXT NOT NULL CHECK (source IN ('Claude', 'website')),
    position    INTEGER NOT NULL,       -- each source takes groups in a random order. This is it
    target      TEXT NOT NULL,          -- JSON, from the IRS files
    answer      TEXT NOT NULL,          -- JSON, in research.ANSWER_FORMAT
    page_checks TEXT NOT NULL,          -- JSON, one result for each claim, in order
    found_at    TEXT NOT NULL
) STRICT;
INSERT INTO every_finding
    SELECT ein, 'Claude', position, target, answer, page_checks, found_at
    FROM findings JOIN sample USING (ein);
CREATE TABLE every_hand_check (
    ein        TEXT PRIMARY KEY REFERENCES every_finding (ein) ON DELETE CASCADE,
    same_group TEXT NOT NULL CHECK (same_group IN ('yes', 'no', 'unsure')),
    usable     TEXT NOT NULL CHECK (usable IN ('yes', 'no', 'unsure')),
    note       TEXT NOT NULL,
    checked_on TEXT NOT NULL
) STRICT;
INSERT INTO every_hand_check SELECT * FROM hand_checks;
DROP TABLE hand_checks;
DROP TABLE findings;
ALTER TABLE every_finding RENAME TO findings;
ALTER TABLE every_hand_check RENAME TO hand_checks;

CREATE TABLE sites (                    -- every website that was read, whatever came of it
    ein     TEXT PRIMARY KEY,
    outcome TEXT NOT NULL,
    read_at TEXT NOT NULL
) STRICT;
""",
    """
CREATE TABLE screened (                 -- everyone we've looked up on the lists in screening.py
    organization TEXT PRIMARY KEY,      -- "group:<EIN>" or "parent:<group number>", as in drafts
    left_out     TEXT NOT NULL,         -- why nobody may write to it. Blank if we may
    checked      TEXT NOT NULL          -- the day we last made sure to have the newest lists
) STRICT;
-- Whether the owner has decided not to write to a group, whatever the lists say.
ALTER TABLE hand_checks ADD COLUMN left_out INTEGER NOT NULL DEFAULT 0;
""",
)
"""The database layout, one step for each version. Opening an older file adds what it's missing."""

_ADDED = """
CREATE TABLE IF NOT EXISTS deadlines (  -- the ones that messages have to give, by the newest files
    organization TEXT PRIMARY KEY,      -- as in drafts. For a parent, it's the head office's own
    due          TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS draft_deadlines (  -- the ones that each draft was written with
    draft_id INTEGER NOT NULL REFERENCES drafts (id) ON DELETE CASCADE,
    ein      TEXT NOT NULL,
    due      TEXT NOT NULL,
    PRIMARY KEY (draft_id, ein)
) STRICT;
"""
"""Added without a new version, so that the last release can still open the file if we go back."""


class StoreError(Exception):
    """The database file can't be used."""


class ApprovalError(Exception):
    """A draft can't be approved as it stands."""


class Evidence(NamedTuple):
    """One thing we say about an organization, and the page that says it."""

    claim: str
    source_url: str
    checked_on: dt.date
    quote: str = ""
    dated: str = ""
    page_check: str = ""


REMINDER = ":reminder"
"""Ends the key of a reminder. The rest is the key of the first message."""

ANSWER = "answer:"
"""Starts the key of an answer, which goes on with the organization's key and the reply's number."""


BY_HAND = "<by-hand."
"""Starts the ID of anything the owner recorded because it didn't go or come by email."""

MADE_UP = "@localhost>"
"""Ends an ID that we gave a message ourselves, because it had none that could be used."""


THEY_SAID_STOP = "they asked us to stop"


class Kind(StrEnum):
    """What a reply turned out to be."""

    UNSORTED = "needs reading"
    STOP = "asked us to stop"
    QUESTION = "has a question"
    WILL_FILE = "will take care of it"
    FILED = "already filed"
    CLOSED = "has closed"
    WRONG = "wrong person"
    DOUBTS = "doubts it's real"
    UPSET = "unhappy with us"
    OTHER = "something else"
    AUTOMATIC = "automatic reply"
    BOUNCED = "didn't arrive"


class Subject(NamedTuple):
    """A group a draft is about, and what the draft says about it."""

    ein: str
    last_filed: Month
    due: dt.date | None = None
    """None if an older version wrote the draft."""


class Standing(NamedTuple):
    """What the newest IRS files say about a group."""

    status: str
    last_filed: Month | None
    """None if the files don't have the group."""
    as_of: dt.date
    is_parent: bool = False
    files: str = ""
    """A mark for the files this comes from, and for the program that read them."""


class Sent(NamedTuple):
    """A message that went out, or may have."""

    draft_key: str
    organization: str
    address: str
    message_id: str
    method: str
    state: str
    """"started" means the connection broke and nobody knows. It's never sent again by itself."""
    note: str
    started_at: dt.datetime
    day: dt.date
    """The day it went out, on this computer's calendar."""


class Half(StrEnum):
    """When a group in the test hears from us."""

    FEBRUARY = "February"
    APRIL = "April"


class Drawn(NamedTuple):
    """A group in the test."""

    ein: str
    half: Half
    last_filed: Month
    """The last filing the IRS had from it on the day of the draw."""
    address: str = ""
    """Its contact, as messages.same_address writes it."""


class Result(NamedTuple):
    """Whether a group had filed by the time the test's result was recorded."""

    ein: str
    filed: bool
    as_of: dt.date


class SavedReply(NamedTuple):
    id: int
    message_id: str
    organization: str
    """Blank if nobody has said yet who it's about."""
    from_address: str
    received_at: dt.datetime
    subject: str
    body: str
    kind: Kind
    summary: str
    done: bool
    failed_address: str = ""
    """For a failed delivery, which of the addresses we wrote to it was for, if that's clear."""

    @property
    def is_by_hand(self) -> bool:
        """Whether the owner noted it down, because it didn't come by email."""
        return self.message_id.startswith(BY_HAND)


class Draft(NamedTuple):
    key: str
    organization: str
    recipient: str
    channel: str
    address: str
    message: Message
    as_of: dt.date
    due: dt.date
    evidence: tuple[Evidence, ...] = ()
    edited: bool = False
    subjects: tuple[Subject, ...] = ()
    revision: int = 1
    """Goes up with every change, even one that's later undone."""

    @property
    def organization_key(self) -> str:
        """The same for a first message, its reminder and any answers."""
        if self.is_answer:
            return self.key.removeprefix(ANSWER).rpartition(":")[0]
        return self.key.removesuffix(REMINDER)

    @property
    def is_answer(self) -> bool:
        """Whether it answers someone who wrote to us, so it isn't outreach."""
        return self.key.startswith(ANSWER)

    @property
    def reply_number(self) -> int:
        """For an answer, the number of the reply it answers."""
        return int(self.key.rpartition(":")[2])

    @property
    def is_reminder(self) -> bool:
        return self.key.endswith(REMINDER)

    @property
    def fingerprint(self) -> str:
        """Changes if a single character of the text or the address does."""
        return messages.fingerprint(self.channel, self.address, self.message)

    def problems(self) -> list[str]:
        """Reasons this draft can't be approved."""
        found = messages.problems(self.message, self.as_of)
        if self.channel == "web form":
            is_complete = re.fullmatch(r"https://[^\s/]+\.[^\s]+", self.address) is not None
        else:
            is_complete = messages.is_email_address(self.address)
        if not is_complete:
            found.append(f"This isn't one complete address for {self.channel}: {self.address}")
        return found


class Decision(NamedTuple):
    verdict: str
    reason: str
    decided_at: dt.datetime


class HandCheck(NamedTuple):
    """What a person concluded from the sources themselves."""

    same_group: str
    usable: str
    note: str
    checked_on: dt.date
    left_out: bool = False
    """Whether the owner would rather not write to this group, whatever the contact is like."""


class Source(StrEnum):
    """Where a finding comes from."""

    CLAUDE = "Claude"
    WEBSITE = "website"


class Finding(NamedTuple):
    """What the research says about one group. A lead, until a person has checked it."""

    target: Target
    answer: dict[str, Any]
    page_checks: dict[str, Any]
    hand_check: HandCheck | None
    found_on: dt.date
    source: Source = Source.CLAUDE

    @property
    def organization_key(self) -> str:
        """The same as a draft's."""
        return f"group:{self.target.ein}"

    @property
    def holds_up(self) -> bool:
        """Whether a person has read the sources and found that we can write to this contact."""
        check = self.hand_check
        return check is not None and (*check[:2], check.left_out) == ("yes", "yes", False)

    def evidence(self) -> list[Evidence]:
        """Every claim with its source, and what plain code found when it opened the page."""
        return [
            Evidence(
                claim["claim"],
                claim["url"],
                self.found_on,
                claim["quote"],
                claim["date"] or "",
                check,
            )
            for claim, check in zip(claims(self.answer), self.page_checks["claims"], strict=True)
        ]


@contextmanager
def open_store(data_dir: Path) -> Iterator[Store]:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "filed-in-time.sqlite3"
    # Every change saves itself, so nothing keeps the file locked while a command waits.
    connection = sqlite3.connect(path, timeout=30, isolation_level=None)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        (version,) = connection.execute("PRAGMA user_version").fetchone()
        (tables,) = connection.execute("SELECT count(*) FROM sqlite_master").fetchone()
        if (tables and not version) or version > len(_STEPS):
            raise StoreError(f"{path} was made by another version of this program. Move it aside")
        for number, step in enumerate(_STEPS[version:], version + 1):
            connection.executescript(f"BEGIN; {step} PRAGMA user_version = {number}; COMMIT;")
        connection.executescript(_ADDED)
        yield Store(connection)
    finally:
        connection.close()


class Store:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    @contextmanager
    def _together(self) -> Iterator[None]:
        """Make several changes as one: all of them or, if anything goes wrong, none."""
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._connection.execute("ROLLBACK")
            raise
        self._connection.execute("COMMIT")

    # Drafts

    def save(self, drafts: Iterable[Draft], replace: bool = False) -> int:
        """Add drafts, replacing earlier ones. Returns how many it left alone.

        A draft the owner has edited or decided on is overwritten only if they ask for that with
        `replace`, and one that has been sent never is.
        """
        kept = 0
        for draft in drafts:
            earlier = self.draft(draft.key)
            theirs = earlier and (earlier.edited or self.decision(earlier))
            if self.sent(draft.key) or (theirs and not replace):
                kept += 1
                continue
            with self._together():
                self._save(draft, earlier.revision + 1 if earlier else 1)
        return kept

    def _save(self, draft: Draft, revision: int) -> None:
        self._connection.execute("DELETE FROM drafts WHERE key = ?", (draft.key,))
        row = self._connection.execute(
            "INSERT INTO drafts (key, organization, recipient, channel, address, subject, "
            "body, as_of, due, revision) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                draft.key,
                draft.organization,
                draft.recipient,
                draft.channel,
                draft.address,
                draft.message.subject,
                draft.message.body,
                draft.as_of.isoformat(),
                draft.due.isoformat(),
                revision,
            ),
        )
        self._connection.execute("DELETE FROM subjects WHERE draft_key = ?", (draft.key,))
        self._connection.executemany(
            "INSERT INTO subjects (draft_key, ein, last_filed) VALUES (?, ?, ?)",
            [(draft.key, subject.ein, str(subject.last_filed)) for subject in draft.subjects],
        )
        self._connection.executemany(
            "INSERT INTO draft_deadlines (draft_id, ein, due) VALUES (?, ?, ?)",
            [(row.lastrowid, s.ein, s.due.isoformat()) for s in draft.subjects if s.due],
        )
        self._connection.executemany(
            "INSERT INTO evidence (draft_id, claim, source_url, checked_on, quote, dated, "
            "page_check) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    row.lastrowid,
                    item.claim,
                    item.source_url,
                    item.checked_on.isoformat(),
                    item.quote,
                    item.dated,
                    item.page_check,
                )
                for item in draft.evidence
            ],
        )

    def drafts(self) -> list[Draft]:
        rows = self._connection.execute("SELECT * FROM drafts ORDER BY due, id").fetchall()
        return [self._draft(row) for row in rows]

    def draft(self, key: str) -> Draft | None:
        row = self._connection.execute("SELECT * FROM drafts WHERE key = ?", (key,)).fetchone()
        return self._draft(row) if row else None

    def _draft(self, row: sqlite3.Row) -> Draft:
        evidence = self._connection.execute(
            "SELECT * FROM evidence WHERE draft_id = ? ORDER BY id", (row["id"],)
        )
        return Draft(
            key=row["key"],
            organization=row["organization"],
            recipient=row["recipient"],
            channel=row["channel"],
            address=row["address"],
            message=Message(row["subject"], row["body"]),
            as_of=dt.date.fromisoformat(row["as_of"]),
            due=dt.date.fromisoformat(row["due"]),
            evidence=tuple(
                Evidence(
                    item["claim"],
                    item["source_url"],
                    dt.date.fromisoformat(item["checked_on"]),
                    item["quote"],
                    item["dated"],
                    item["page_check"],
                )
                for item in evidence
            ),
            edited=bool(row["edited"]),
            subjects=tuple(
                Subject(
                    subject["ein"],
                    _month(subject["last_filed"]),
                    dt.date.fromisoformat(subject["due"]) if subject["due"] else None,
                )
                for subject in self._connection.execute(
                    "SELECT ein, last_filed, due FROM subjects LEFT JOIN "
                    "(SELECT ein, due FROM draft_deadlines WHERE draft_id = ?) USING (ein) "
                    "WHERE draft_key = ? ORDER BY ein",
                    (row["id"], row["key"]),
                )
            ),
            revision=row["revision"],
        )

    def edit(self, key: str, address: str, message: Message) -> None:
        """Save the owner's own wording. A change cancels any approval, for good."""
        if self.sent(key):
            raise ApprovalError("This has gone out, so its text is kept as it was.")
        self._connection.execute(
            "UPDATE drafts SET address = ?1, subject = ?2, body = ?3, edited = 1, "
            "revision = revision + (address != ?1 OR subject != ?2 OR body != ?3) WHERE key = ?4",
            (address, message.subject, message.body, key),
        )

    def sign(self, sender: Sender) -> None:
        """Fill in the sender wherever a draft is still missing one."""
        for blank, value in zip(messages.UNKNOWN_SENDER, sender, strict=True):
            self._connection.execute(
                "UPDATE drafts SET body = replace(body, ?1, ?2), revision = revision + 1 "
                "WHERE instr(body, ?1)",
                (blank, value),
            )

    # Decisions

    def approve(self, key: str, fingerprint: str) -> None:
        """Record the owner's OK for one exact text to one exact recipient.

        `fingerprint` is of the draft the owner was looking at. If it has changed since, or has a
        problem, nothing is recorded.
        """
        draft = self.draft(key)
        if draft is None or draft.fingerprint != fingerprint:
            raise ApprovalError("This draft has changed since you opened it. Please read it again.")
        if problems := draft.problems():
            raise ApprovalError(" ".join(problems))
        self._decide(draft, "approved", "")

    def reject(self, key: str, reason: str) -> None:
        if draft := self.draft(key):
            self._decide(draft, "rejected", reason)

    def _decide(self, draft: Draft, verdict: str, reason: str) -> None:
        self._connection.execute(
            "INSERT INTO decisions (draft_key, verdict, fingerprint, reason, decided_at, "
            "revision) VALUES (?, ?, ?, ?, ?, ?)",
            (draft.key, verdict, draft.fingerprint, reason, _now(), draft.revision),
        )

    def decision(self, draft: Draft) -> Decision | None:
        """The owner's latest decision, if the draft hasn't changed since."""
        row = self._connection.execute(
            "SELECT * FROM decisions WHERE draft_key = ? ORDER BY id DESC LIMIT 1", (draft.key,)
        ).fetchone()
        if row is None:
            return None
        if (row["fingerprint"], row["revision"]) != (draft.fingerprint, draft.revision):
            return None
        decided_at = dt.datetime.fromisoformat(row["decided_at"])
        return Decision(row["verdict"], row["reason"], decided_at)

    def is_approved(self, draft: Draft) -> bool:
        """Whether the owner approved this draft exactly as it stands, and it's still sound."""
        decision = self.decision(draft)
        return (
            decision is not None
            and decision.verdict == "approved"
            and draft == self.draft(draft.key)
            and not draft.problems()
        )

    def approved(self) -> list[Draft]:
        """The only drafts that may ever be sent."""
        return [draft for draft in self.drafts() if self.is_approved(draft)]

    # Sending

    def start_send(
        self, draft: Draft, message_id: str, method: str = "email", limit: int | None = None
    ) -> bool:
        """Record that a message is about to go out, before it does.

        If anything fails after this, the record stays, and the message can't be sent again.
        Returns False, and records nothing, if there's a record already or if `limit` emails have
        gone out today. One statement does it all, so two runs at once can't both get through.
        """
        now = _now()
        added = self._connection.execute(
            "INSERT OR IGNORE INTO sends (draft_key, organization, address, fingerprint, "
            "message_id, method, state, note, started_at, day, address_key) "
            "SELECT ?1, ?2, ?3, ?4, ?5, ?6, 'started', '', ?7, ?8, ?10 WHERE ?9 IS NULL OR ?9 > "
            "(SELECT count(*) FROM sends "
            "WHERE method = 'email' AND state != 'refused' AND day = ?8)",
            (
                draft.key,
                draft.organization_key,
                draft.address,
                draft.fingerprint,
                message_id,
                method,
                now,
                _local_day(now).isoformat(),
                limit,
                messages.same_address(draft.address),
            ),
        )
        return added.rowcount > 0

    def finish_send(self, message_id: str, state: str, note: str = "") -> None:
        """Say how a message that was started ended. Once that's known, this changes nothing."""
        self._connection.execute(
            "UPDATE sends SET state = ?, note = ? WHERE message_id = ? AND state = 'started'",
            (state, note, message_id),
        )

    def found_copy(self, message_id: str) -> None:
        """A copy of a message is in the mailbox, so it went out, whatever we thought before.

        Changes nothing if the same draft was sent again since. That one is on record already.
        """
        self._connection.execute(
            "UPDATE OR IGNORE sends SET state = 'sent', note = 'found in the mailbox' "
            "WHERE message_id = ? AND state != 'sent'",
            (message_id,),
        )

    def sends(self) -> list[Sent]:
        return [_sent(row) for row in self._connection.execute("SELECT * FROM sends ORDER BY id")]

    def sent(self, draft_key: str) -> Sent | None:
        """The send of this draft that went out, or may have."""
        rows = self._connection.execute(
            "SELECT * FROM sends WHERE draft_key = ? AND state != 'refused'", (draft_key,)
        )
        return next(map(_sent, rows), None)

    def sent_today(self) -> int:
        """How many emails have gone out today, or may have."""
        row = self._connection.execute(
            "SELECT count(*) AS count FROM sends "
            "WHERE method = 'email' AND state != 'refused' AND day = ?",
            (_local_day(_now()).isoformat(),),
        ).fetchone()
        return int(row["count"])

    def failures(self) -> tuple[int, int]:
        """How many messages didn't arrive, as far as the owner hasn't looked, and of how many."""
        row = self._connection.execute(
            "SELECT (SELECT count(*) FROM replies WHERE kind = ? AND NOT done) AS failed, "
            "(SELECT count(*) FROM sends) AS tried",
            (Kind.BOUNCED,),
        ).fetchone()
        return row["failed"], row["tried"]

    def was_refused(self, draft_key: str) -> bool:
        """Whether a mail server has turned this draft down before."""
        query = "SELECT 1 FROM sends WHERE draft_key = ? AND state = 'refused' LIMIT 1"
        return any(self._connection.execute(query, (draft_key,)))

    def why_never(self, organization: str, address: str) -> str:
        """Why no outreach may go to this organization or address. Blank if it may."""
        if self._concerns(Kind.STOP, organization, address):
            return THEY_SAID_STOP
        if self._concerns(Kind.UPSET, organization, address):
            return "they were unhappy to hear from us"
        return "mail to it doesn't arrive" if self._is_dead(address) else ""

    def _concerns(self, kind: Kind, organization: str, address: str) -> bool:
        """Whether an email of this kind is about an organization or an address.

        It's about the organization, whoever wrote it, and every address we've used for that
        organization, because the same address can serve another one.
        """
        query = (
            "SELECT 1 FROM replies WHERE kind = ?1 AND ("
            "(organization != '' AND organization = ?2) "
            "OR (from_address != '' AND from_address = ?3) "
            "OR organization IN (SELECT organization FROM sends WHERE address_key = ?3)) "
            "LIMIT 1"
        )
        wanted = (kind, organization, messages.same_address(address))
        return any(self._connection.execute(query, wanted))

    def _is_dead(self, address: str) -> bool:
        """Whether mail to an address has failed. If a report doesn't say which, that's each one."""
        query = (
            "SELECT 1 FROM replies WHERE kind = ?1 AND (failed_address = ?2 "
            "OR (failed_address = '' AND organization IN "
            "(SELECT organization FROM sends WHERE address_key = ?2))) LIMIT 1"
        )
        return any(self._connection.execute(query, (Kind.BOUNCED, messages.same_address(address))))

    def has_unread(self, address: str) -> bool:
        """Whether an email from an address, or about something we sent there, is still unread."""
        query = (
            "SELECT 1 FROM replies WHERE NOT done AND (from_address = ?1 "
            "OR organization IN (SELECT organization FROM sends WHERE address_key = ?1)) LIMIT 1"
        )
        return any(self._connection.execute(query, (messages.same_address(address),)))

    def subjects(self) -> set[str]:
        """The EIN of every group that a draft is about or that we've researched."""
        rows = self._connection.execute("SELECT ein FROM subjects UNION SELECT ein FROM findings")
        return {row["ein"] for row in rows}

    def parents(self) -> set[str]:
        """The group number of every parent organization that a draft is for."""
        rows = self._connection.execute("SELECT key FROM drafts WHERE key LIKE 'parent:%'")
        return {row["key"].split(":")[1] for row in rows}

    def save_screening(self, left_out: Mapping[str, str], checked: dt.date) -> None:
        """Keep why nobody may write to each of these organizations, or a blank if we may."""
        with self._together():
            self._connection.executemany(
                "INSERT OR REPLACE INTO screened (organization, left_out, checked) "
                "VALUES (?, ?, ?)",
                [(who, why, checked.isoformat()) for who, why in left_out.items()],
            )

    def left_out(self) -> dict[str, str]:
        """Who nobody may write to, going by the public lists, and why."""
        rows = self._connection.execute("SELECT * FROM screened WHERE left_out != ''")
        return {row["organization"]: row["left_out"] for row in rows}

    def screened_on(self, organization: str) -> dt.date | None:
        """How recent the lists were that an organization was looked up on. None if it wasn't."""
        query = "SELECT checked FROM screened WHERE organization = ?"
        rows = self._connection.execute(query, (organization,))
        return next((dt.date.fromisoformat(row["checked"]) for row in rows), None)

    def save_standings(self, standings: dict[str, Standing]) -> None:
        with self._together():
            self._connection.executemany(
                "INSERT OR REPLACE INTO standings "
                "(ein, status, last_filed, as_of, is_parent, files) VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (
                        ein,
                        standing.status,
                        str(standing.last_filed) if standing.last_filed else None,
                        standing.as_of.isoformat(),
                        standing.is_parent,
                        standing.files,
                    )
                    for ein, standing in standings.items()
                ],
            )

    def out_of_date(self, draft_key: str, newest: dt.date) -> int:
        """How many groups in a draft no longer stand the way it says, going by the newest files."""
        row = self._connection.execute(
            "SELECT count(*) AS changed FROM subjects LEFT JOIN standings USING (ein) "
            "WHERE draft_key = ? AND NOT coalesce(standings.status = ? "
            "AND standings.last_filed = subjects.last_filed AND standings.as_of >= ?, 0)",
            (draft_key, Status.AT_RISK, newest.isoformat()),
        ).fetchone()
        return int(row["changed"])

    def standings(self) -> dict[str, Standing]:
        return {
            row["ein"]: Standing(
                row["status"],
                _month(row["last_filed"]) if row["last_filed"] else None,
                dt.date.fromisoformat(row["as_of"]),
                bool(row["is_parent"]),
                row["files"],
            )
            for row in self._connection.execute("SELECT * FROM standings")
        }

    # Replies

    def save_reply(
        self,
        message_id: str,
        organization: str,
        from_address: str,
        received_at: dt.datetime,
        subject: str,
        body: str,
        kind: Kind,
        done: bool = False,
        failed_address: str = "",
    ) -> bool:
        """Keep a reply. Returns whether it's new.

        The same Message-ID isn't enough to call it a repeat. Some mail programs use one twice, and
        the second email could be a request to stop.
        """
        saved = self._connection.execute(
            "INSERT INTO replies (message_id, organization, from_address, received_at, "
            "subject, body, kind, summary, done, failed_address) "
            "SELECT ?1, ?2, ?3, ?4, ?5, ?6, ?7, '', ?8, ?9 "
            "WHERE NOT EXISTS (SELECT 1 FROM replies WHERE message_id = ?1 "
            "AND from_address = ?3 AND subject = ?5 AND body = ?6)",
            (
                message_id,
                organization,
                from_address,
                received_at.isoformat(),
                subject,
                body,
                kind,
                done,
                messages.same_address(failed_address),
            ),
        )
        return saved.rowcount > 0

    def sort_reply(self, reply: SavedReply, kind: Kind, summary: str = "") -> bool:
        """Say what a reply is. A blank summary leaves the one it has.

        Returns False, and changes nothing, if someone has said something else since `reply` was
        loaded. It may have turned out to be a request to stop.
        """
        changed = self._connection.execute(
            "UPDATE replies SET kind = ?1, summary = iif(?2 = '', summary, ?2) "
            "WHERE id = ?3 AND kind = ?4",
            (kind, summary, reply.id, reply.kind),
        )
        return changed.rowcount > 0

    def place_reply(self, number: int, organization: str, done: bool) -> None:
        """Say which organization a reply is about, and whether that's all there was to do."""
        self._connection.execute(
            "UPDATE replies SET organization = ?, done = ? WHERE id = ?",
            (organization, done, number),
        )

    def unplaced(self) -> int:
        """How many emails nobody has matched to an organization, or set aside, yet."""
        query = "SELECT count(*) AS waiting FROM replies WHERE organization = '' AND NOT done"
        return int(self._connection.execute(query).fetchone()["waiting"])

    def finish_reply(self, number: int) -> None:
        self._connection.execute("UPDATE replies SET done = 1 WHERE id = ?", (number,))

    def replies(self) -> list[SavedReply]:
        """Every reply, the newest first."""
        rows = self._connection.execute("SELECT * FROM replies ORDER BY received_at DESC, id DESC")
        return [_reply(row) for row in rows]

    def reply(self, number: int) -> SavedReply | None:
        rows = self._connection.execute("SELECT * FROM replies WHERE id = ?", (number,))
        return next(map(_reply, rows), None)

    def has_answered(self, organization: str) -> bool:
        """Whether someone there may have been in touch.

        An email that looks automatic counts until the owner has read it and set it aside. Help
        desks label what people write as automatic, too. And once we've answered, it doesn't matter
        what the label says.
        """
        query = (
            "SELECT 1 FROM replies WHERE organization = ?1 AND kind != ?2 "
            "AND NOT (kind = ?3 AND done) UNION ALL "
            "SELECT 1 FROM sends WHERE organization = ?1 AND draft_key LIKE ?4 LIMIT 1"
        )
        wanted = (organization, Kind.BOUNCED, Kind.AUTOMATIC, f"{ANSWER}%")
        return any(self._connection.execute(query, wanted))

    def read_to(self, mailbox: str) -> dict[str, tuple[str, int]]:
        """How far each folder of a mailbox has been read: its numbering, and the last number."""
        rows = self._connection.execute("SELECT * FROM folders WHERE mailbox = ?", (mailbox,))
        return {row["folder"]: (row["numbering"], row["last_read"]) for row in rows}

    def has_read(self, mailbox: str, folder: str, numbering: str, number: int) -> None:
        """Remember that everything in a folder has been read, up to and including this email."""
        self._connection.execute(
            "INSERT INTO folders (mailbox, folder, numbering, last_read) VALUES (?, ?, ?, ?) "
            "ON CONFLICT DO UPDATE SET numbering = excluded.numbering, last_read = "
            "iif(numbering = excluded.numbering, max(last_read, excluded.last_read), "
            "excluded.last_read)",
            (mailbox, folder, numbering, number),
        )

    # The test. trial.py holds its rules.

    def save_draw(self, drawn: Iterable[Drawn]) -> None:
        with self._together():
            self._connection.executemany(
                "INSERT INTO draw (ein, half, last_filed, address, drawn_at) "
                "VALUES (?, ?, ?, ?, ?)",
                [(g.ein, g.half, str(g.last_filed), g.address, _now()) for g in drawn],
            )

    def drawn(self) -> list[Drawn]:
        rows = self._connection.execute("SELECT * FROM draw ORDER BY ein")
        return [
            Drawn(row["ein"], Half(row["half"]), _month(row["last_filed"]), row["address"])
            for row in rows
        ]

    def april_addresses(self) -> set[str]:
        """Every address of the April half, as drawn and as the owner has corrected it since."""
        rows = self._connection.execute(
            "SELECT address FROM draw WHERE half = ?1 UNION SELECT drafts.address FROM drafts "
            "JOIN draw ON drafts.key = 'group:' || draw.ein WHERE half = ?1",
            (Half.APRIL,),
        )
        return {messages.same_address(row["address"]) for row in rows}

    def save_results(self, results: Iterable[Result]) -> None:
        with self._together():
            self._connection.executemany(
                "INSERT INTO results (ein, filed, as_of, recorded_at) VALUES (?, ?, ?, ?)",
                [(r.ein, r.filed, r.as_of.isoformat(), _now()) for r in results],
            )

    def results(self) -> list[Result]:
        rows = self._connection.execute("SELECT * FROM results ORDER BY ein")
        return [
            Result(row["ein"], bool(row["filed"]), dt.date.fromisoformat(row["as_of"]))
            for row in rows
        ]

    # Research

    def save_sample(self, targets: Iterable[Target]) -> None:
        """Add groups to the sample, after the ones already in it."""
        query = "SELECT coalesce(max(position), 0) AS last FROM sample"
        last = self._connection.execute(query).fetchone()["last"]
        with self._together():
            self._connection.executemany(
                "INSERT INTO sample (ein, position, target) VALUES (?, ?, ?)",
                [
                    (target.ein, position, target.to_json())
                    for position, target in enumerate(targets, last + 1)
                ],
            )

    def sample(self) -> list[Target]:
        rows = self._connection.execute("SELECT target FROM sample ORDER BY position")
        return [Target.from_json(row["target"]) for row in rows]

    def record_call(self, about: str, reply: Reply) -> None:
        """Log a call to Claude and save at once, so money spent is never forgotten."""
        self._connection.execute(
            "INSERT INTO calls (about, called_at, model, stop_reason, usage, cost_usd, request_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                about,
                _now(),
                MODEL,
                reply.stop_reason,
                json.dumps(reply.usage),
                reply.cost,
                reply.request_id,
            ),
        )

    def costs(self) -> list[float]:
        """What each call made to research a group has cost."""
        rows = self._connection.execute(
            "SELECT cost_usd FROM calls WHERE about IN (SELECT ein FROM sample)"
        )
        return [row["cost_usd"] for row in rows]

    def spent(self) -> float:
        """Everything ever spent, on research and on sorting replies."""
        row = self._connection.execute("SELECT total(cost_usd) AS spent FROM calls").fetchone()
        return float(row["spent"])

    def save_finding(
        self, target: Target, answer: dict[str, Any], page_checks: dict[str, Any]
    ) -> None:
        """Keep Claude's answer about a group in the sample."""
        self._connection.execute(
            "INSERT OR REPLACE INTO findings "
            "(ein, source, position, target, answer, page_checks, found_at) "
            "SELECT ein, ?, position, target, ?, ?, ? FROM sample WHERE ein = ?",
            (Source.CLAUDE, json.dumps(answer), json.dumps(page_checks), _now(), target.ein),
        )

    def save_site(
        self,
        target: Target,
        position: int,
        outcome: str,
        answer: dict[str, Any] | None = None,
        page_checks: dict[str, Any] | None = None,
    ) -> None:
        """Note that a group's website was read. With an answer, there's a contact to check.

        A contact that was found before is never replaced.
        """
        with self._together():
            self._connection.execute(
                "INSERT INTO sites (ein, outcome, read_at) VALUES (?1, ?2, ?3) "
                "ON CONFLICT DO UPDATE SET outcome = ?2, read_at = ?3 "
                "WHERE ein NOT IN (SELECT ein FROM findings)",
                (target.ein, outcome, _now()),
            )
            if answer:
                self._connection.execute(
                    "INSERT OR IGNORE INTO findings "
                    "(ein, source, position, target, answer, page_checks, found_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        target.ein,
                        Source.WEBSITE,
                        position,
                        target.to_json(),
                        json.dumps(answer),
                        json.dumps(page_checks),
                        _now(),
                    ),
                )

    def deadline(self, organization: str) -> dt.date | None:
        """The one that a message has to give, by the newest files.

        A parent organization has one only if its head office may lose its own status.
        """
        query = "SELECT due FROM deadlines WHERE organization = ?"
        row = self._connection.execute(query, (organization,)).fetchone()
        return dt.date.fromisoformat(row["due"]) if row else None

    def save_deadlines(self, deadlines: Mapping[str, dt.date | None]) -> None:
        """Keep them up to date for everyone we've drafted for or researched.

        One moves if a group changes its tax year, or if the rule in this program is corrected. A
        parent organization has none (None) unless its head office may lose its own status.
        """
        with self._together():
            self._connection.executemany(
                "DELETE FROM deadlines WHERE organization = ?", [(who,) for who in deadlines]
            )
            self._connection.executemany(
                "INSERT INTO deadlines VALUES (?, ?)",
                [(who, due.isoformat()) for who, due in deadlines.items() if due],
            )
            for row in self._connection.execute("SELECT ein, target FROM findings").fetchall():
                target = Target.from_json(row["target"])
                due = deadlines.get(f"group:{target.ein}") or target.due
                if due != target.due:
                    self._connection.execute(
                        "UPDATE findings SET target = ? WHERE ein = ?",
                        (target._replace(due=due).to_json(), target.ein),
                    )

    def sites(self) -> dict[str, str]:
        """How each website that was read turned out, by EIN."""
        rows = self._connection.execute("SELECT ein, outcome FROM sites")
        return {row["ein"]: row["outcome"] for row in rows}

    def save_hand_check(self, ein: str, check: HandCheck) -> None:
        self._connection.execute(
            "INSERT OR REPLACE INTO hand_checks "
            "(ein, same_group, usable, note, checked_on, left_out) VALUES (?, ?, ?, ?, ?, ?)",
            (
                ein,
                check.same_group,
                check.usable,
                check.note,
                check.checked_on.isoformat(),
                check.left_out,
            ),
        )

    def holds_up(self, ein: str) -> bool:
        """The same as `Finding.holds_up`, for one group."""
        query = (
            "SELECT 1 FROM hand_checks WHERE ein = ? AND same_group = 'yes' AND usable = 'yes' "
            "AND NOT left_out"
        )
        return any(self._connection.execute(query, (ein,)))

    def findings(self) -> list[Finding]:
        """In the order the groups were drawn, so the first 30 from each source are a random 30."""
        rows = self._connection.execute(
            "SELECT * FROM findings LEFT JOIN hand_checks USING (ein) ORDER BY source, position"
        )
        return [
            Finding(
                target=Target.from_json(row["target"]),
                answer=json.loads(row["answer"]),
                page_checks=json.loads(row["page_checks"]),
                hand_check=HandCheck(
                    row["same_group"],
                    row["usable"],
                    row["note"],
                    dt.date.fromisoformat(row["checked_on"]),
                    bool(row["left_out"]),
                )
                if row["same_group"]
                else None,
                found_on=dt.datetime.fromisoformat(row["found_at"]).date(),
                source=Source(row["source"]),
            )
            for row in rows
        ]


def _sent(row: sqlite3.Row) -> Sent:
    return Sent(
        row["draft_key"],
        row["organization"],
        row["address"],
        row["message_id"],
        row["method"],
        row["state"],
        row["note"],
        dt.datetime.fromisoformat(row["started_at"]),
        dt.date.fromisoformat(row["day"]),
    )


def _reply(row: sqlite3.Row) -> SavedReply:
    return SavedReply(
        row["id"],
        row["message_id"],
        row["organization"],
        row["from_address"],
        dt.datetime.fromisoformat(row["received_at"]),
        row["subject"],
        row["body"],
        Kind(row["kind"]),
        row["summary"],
        bool(row["done"]),
        row["failed_address"],
    )


def _month(text: str) -> Month:
    return Month(int(text[:4]), int(text[5:]))


def _local_day(moment: str) -> dt.date:
    return dt.datetime.fromisoformat(moment).astimezone().date()


def _now() -> str:
    return dt.datetime.now(tz=dt.UTC).isoformat(timespec="seconds")
