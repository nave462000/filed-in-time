"""The private database: drafts and the evidence behind them, research, spending and approvals.

It lives in the data folder, which git ignores. The rules about approval are enforced here, so they
hold whatever page or command is asking.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
from collections.abc import Iterable, Iterator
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
CREATE TABLE subjects (                 -- the groups each draft is about, as it describes them
    draft_key  TEXT NOT NULL,
    ein        TEXT NOT NULL,
    last_filed TEXT NOT NULL,           -- YYYY-MM
    PRIMARY KEY (draft_key, ein)
) STRICT;

CREATE TABLE standings (                -- where those groups stand in the newest IRS files
    ein        TEXT PRIMARY KEY,
    status     TEXT NOT NULL,
    last_filed TEXT NOT NULL,           -- YYYY-MM
    as_of      TEXT NOT NULL
) STRICT;

CREATE TABLE sends (                    -- every message that went out, or may have
    id           INTEGER PRIMARY KEY,
    draft_key    TEXT NOT NULL,
    organization TEXT NOT NULL,         -- the key without ":reminder"
    address      TEXT NOT NULL,
    fingerprint  TEXT NOT NULL,
    message_id   TEXT NOT NULL UNIQUE,
    method       TEXT NOT NULL CHECK (method IN ('email', 'by hand')),
    state        TEXT NOT NULL CHECK (state IN ('started', 'sent', 'refused')),
    note         TEXT NOT NULL,
    started_at   TEXT NOT NULL
) STRICT;
CREATE UNIQUE INDEX nothing_is_sent_twice ON sends (draft_key) WHERE state != 'refused';
CREATE TRIGGER sends_are_never_deleted BEFORE DELETE ON sends
    BEGIN SELECT RAISE(ABORT, 'the record of a message can''t be deleted'); END;
CREATE TRIGGER a_finished_send_never_changes BEFORE UPDATE ON sends WHEN OLD.state != 'started'
    BEGIN SELECT RAISE(ABORT, 'the record of a finished message can''t be changed'); END;

CREATE TRIGGER what_was_sent_never_changes BEFORE UPDATE OF address, subject, body ON drafts
    WHEN EXISTS (SELECT 1 FROM sends WHERE draft_key = OLD.key AND state != 'refused')
    BEGIN SELECT RAISE(ABORT, 'this has gone out, so its text is kept as it was'); END;
CREATE TRIGGER what_was_sent_is_never_deleted BEFORE DELETE ON drafts
    WHEN EXISTS (SELECT 1 FROM sends WHERE draft_key = OLD.key AND state != 'refused')
    BEGIN SELECT RAISE(ABORT, 'this has gone out, so its text is kept as it was'); END;

CREATE TABLE do_not_contact (           -- for good
    id           INTEGER PRIMARY KEY,
    organization TEXT NOT NULL,
    address      TEXT NOT NULL,         -- in lower case
    reason       TEXT NOT NULL,
    added_at     TEXT NOT NULL
) STRICT;
CREATE TRIGGER do_not_contact_is_for_good BEFORE DELETE ON do_not_contact
    BEGIN SELECT RAISE(ABORT, 'nobody is ever taken off this list'); END;
CREATE TRIGGER do_not_contact_never_changes BEFORE UPDATE ON do_not_contact
    BEGIN SELECT RAISE(ABORT, 'this list is only ever added to'); END;

CREATE TABLE replies (
    id           INTEGER PRIMARY KEY,
    message_id   TEXT NOT NULL UNIQUE,  -- the reply's own
    organization TEXT NOT NULL,
    from_address TEXT NOT NULL,
    received_at  TEXT NOT NULL,
    subject      TEXT NOT NULL,
    body         TEXT NOT NULL,
    kind         TEXT NOT NULL,
    summary      TEXT NOT NULL,
    done         INTEGER NOT NULL DEFAULT 0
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
)
"""The database layout, one step for each version. Opening an older file adds what it's missing."""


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
    """A group a draft is about, and the last filing the draft gives for it."""

    ein: str
    last_filed: Month


class Standing(NamedTuple):
    """What the newest IRS files say about a group."""

    status: str
    last_filed: Month
    as_of: dt.date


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


class Result(NamedTuple):
    """Whether a group had filed by the time the test's result was recorded."""

    ein: str
    filed: bool
    as_of: dt.date


class SavedReply(NamedTuple):
    id: int
    message_id: str
    organization: str
    from_address: str
    received_at: dt.datetime
    subject: str
    body: str
    kind: Kind
    summary: str
    done: bool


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
        pattern = r"[^@\s,;<>]+@[^@\s,;<>]+\.[a-zA-Z]{2,}"
        if self.channel == "web form":
            pattern = r"https://[^\s/]+\.[^\s]+"
        if not re.fullmatch(pattern, self.address):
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


class Finding(NamedTuple):
    """What the research says about one group. A lead, until a person has checked it."""

    target: Target
    answer: dict[str, Any]
    page_checks: dict[str, Any]
    hand_check: HandCheck | None
    found_on: dt.date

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
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        (version,) = connection.execute("PRAGMA user_version").fetchone()
        (tables,) = connection.execute("SELECT count(*) FROM sqlite_master").fetchone()
        if (tables and not version) or version > len(_STEPS):
            raise StoreError(f"{path} was made by another version of this program. Move it aside")
        for number, step in enumerate(_STEPS[version:], version + 1):
            connection.executescript(f"BEGIN; {step} PRAGMA user_version = {number}; COMMIT;")
        with connection:
            yield Store(connection)
    finally:
        connection.close()


class Store:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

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
            self._connection.execute("DELETE FROM drafts WHERE key = ?", (draft.key,))
            row = self._connection.execute(
                "INSERT INTO drafts (key, organization, recipient, channel, address, subject, "
                "body, as_of, due) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                ),
            )
            self._connection.execute("DELETE FROM subjects WHERE draft_key = ?", (draft.key,))
            self._connection.executemany(
                "INSERT INTO subjects (draft_key, ein, last_filed) VALUES (?, ?, ?)",
                [(draft.key, subject.ein, str(subject.last_filed)) for subject in draft.subjects],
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
        return kept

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
                Subject(subject["ein"], _month(subject["last_filed"]))
                for subject in self._connection.execute(
                    "SELECT * FROM subjects WHERE draft_key = ? ORDER BY ein", (row["key"],)
                )
            ),
        )

    def edit(self, key: str, address: str, message: Message) -> None:
        """Save the owner's own wording. An approval of the old wording no longer applies."""
        if self.sent(key):
            raise ApprovalError("This has gone out, so its text is kept as it was.")
        self._connection.execute(
            "UPDATE drafts SET address = ?, subject = ?, body = ?, edited = 1 WHERE key = ?",
            (address, message.subject, message.body, key),
        )

    def sign(self, sender: Sender) -> None:
        """Fill in the sender wherever a draft is still missing one."""
        for blank, value in zip(messages.UNKNOWN_SENDER, sender, strict=True):
            self._connection.execute(
                "UPDATE drafts SET body = replace(body, ?, ?) WHERE instr(body, ?)",
                (blank, value, blank),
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
            "INSERT INTO decisions (draft_key, verdict, fingerprint, reason, decided_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (draft.key, verdict, draft.fingerprint, reason, _now()),
        )

    def decision(self, draft: Draft) -> Decision | None:
        """The owner's latest decision, if it was about this exact text and recipient."""
        row = self._connection.execute(
            "SELECT * FROM decisions WHERE draft_key = ? ORDER BY id DESC LIMIT 1", (draft.key,)
        ).fetchone()
        if row is None or row["fingerprint"] != draft.fingerprint:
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

    def start_send(self, draft: Draft, message_id: str, method: str = "email") -> None:
        """Record that a message is about to go out, and save that before it does.

        If anything fails after this, the record stays, and the message can't be sent again.
        """
        self._connection.execute(
            "INSERT INTO sends (draft_key, organization, address, fingerprint, message_id, method, "
            "state, note, started_at) VALUES (?, ?, ?, ?, ?, ?, 'started', '', ?)",
            (
                draft.key,
                draft.organization_key,
                draft.address,
                draft.fingerprint,
                message_id,
                method,
                _now(),
            ),
        )
        self._connection.commit()

    def finish_send(self, message_id: str, state: str, note: str = "") -> None:
        self._connection.execute(
            "UPDATE sends SET state = ?, note = ? WHERE message_id = ?", (state, note, message_id)
        )
        self._connection.commit()

    def sends(self) -> list[Sent]:
        return [_sent(row) for row in self._connection.execute("SELECT * FROM sends ORDER BY id")]

    def sent(self, draft_key: str) -> Sent | None:
        """The send of this draft that went out, or may have."""
        rows = self._connection.execute(
            "SELECT * FROM sends WHERE draft_key = ? AND state != 'refused'", (draft_key,)
        )
        return next(map(_sent, rows), None)

    def never_contact(self, organization: str, address: str, reason: str) -> None:
        """Leave an organization, an address or both alone, for good."""
        entry = (organization, address.lower(), reason)
        self._connection.execute(
            "INSERT INTO do_not_contact (organization, address, reason, added_at) "
            "SELECT ?1, ?2, ?3, ?4 WHERE NOT EXISTS (SELECT 1 FROM do_not_contact "
            "WHERE organization = ?1 AND address = ?2 AND reason = ?3)",
            (*entry, _now()),
        )
        self._connection.commit()

    def why_never(self, organization: str, address: str) -> str:
        """Why this organization or address must be left alone. Blank if it needn't be."""
        row = self._connection.execute(
            "SELECT reason FROM do_not_contact WHERE organization = ? OR address = ? LIMIT 1",
            (organization, address.lower()),
        ).fetchone()
        return row["reason"] if row else ""

    def subjects(self) -> set[str]:
        """The EIN of every group that a draft is about or that we've researched."""
        rows = self._connection.execute("SELECT ein FROM subjects UNION SELECT ein FROM findings")
        return {row["ein"] for row in rows}

    def save_standings(self, standings: dict[str, Standing]) -> None:
        self._connection.executemany(
            "INSERT OR REPLACE INTO standings (ein, status, last_filed, as_of) VALUES (?, ?, ?, ?)",
            [
                (ein, standing.status, str(standing.last_filed), standing.as_of.isoformat())
                for ein, standing in standings.items()
            ],
        )
        self._connection.commit()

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
                row["status"], _month(row["last_filed"]), dt.date.fromisoformat(row["as_of"])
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
    ) -> bool:
        """Keep a reply. Returns whether it's new."""
        saved = self._connection.execute(
            "INSERT OR IGNORE INTO replies (message_id, organization, from_address, received_at, "
            "subject, body, kind, summary, done) VALUES (?, ?, ?, ?, ?, ?, ?, '', ?)",
            (
                message_id,
                organization,
                from_address,
                received_at.isoformat(),
                subject,
                body,
                kind,
                done,
            ),
        )
        self._connection.commit()
        return saved.rowcount > 0

    def sort_reply(self, number: int, kind: Kind, summary: str = "") -> None:
        """Say what a reply is. A blank summary leaves the one it has."""
        self._connection.execute(
            "UPDATE replies SET kind = ?, summary = iif(? = '', summary, ?) WHERE id = ?",
            (kind, summary, summary, number),
        )
        self._connection.commit()

    def finish_reply(self, number: int) -> None:
        self._connection.execute("UPDATE replies SET done = 1 WHERE id = ?", (number,))
        self._connection.commit()

    def replies(self) -> list[SavedReply]:
        """Every reply, the newest first."""
        rows = self._connection.execute("SELECT * FROM replies ORDER BY received_at DESC, id DESC")
        return [_reply(row) for row in rows]

    def reply(self, number: int) -> SavedReply | None:
        rows = self._connection.execute("SELECT * FROM replies WHERE id = ?", (number,))
        return next(map(_reply, rows), None)

    def has_answered(self, organization: str) -> bool:
        """Whether a person there has written back or been in touch some other way."""
        return any(
            self._connection.execute(
                "SELECT 1 FROM replies WHERE organization = ? AND kind NOT IN (?, ?) LIMIT 1",
                (organization, Kind.AUTOMATIC, Kind.BOUNCED),
            )
        )

    # The test. trial.py holds its rules.

    def save_draw(self, drawn: Iterable[Drawn]) -> None:
        self._connection.executemany(
            "INSERT INTO draw (ein, half, last_filed, drawn_at) VALUES (?, ?, ?, ?)",
            [(group.ein, group.half, str(group.last_filed), _now()) for group in drawn],
        )
        self._connection.commit()

    def drawn(self) -> list[Drawn]:
        rows = self._connection.execute("SELECT * FROM draw ORDER BY ein")
        return [Drawn(row["ein"], Half(row["half"]), _month(row["last_filed"])) for row in rows]

    def save_results(self, results: Iterable[Result]) -> None:
        self._connection.executemany(
            "INSERT INTO results (ein, filed, as_of, recorded_at) VALUES (?, ?, ?, ?)",
            [(result.ein, result.filed, result.as_of.isoformat(), _now()) for result in results],
        )
        self._connection.commit()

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
        self._connection.commit()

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
        self._connection.execute(
            "INSERT OR REPLACE INTO findings (ein, answer, page_checks, found_at) "
            "VALUES (?, ?, ?, ?)",
            (target.ein, json.dumps(answer), json.dumps(page_checks), _now()),
        )
        self._connection.commit()

    def save_hand_check(self, ein: str, check: HandCheck) -> None:
        self._connection.execute(
            "INSERT OR REPLACE INTO hand_checks (ein, same_group, usable, note, checked_on) "
            "VALUES (?, ?, ?, ?, ?)",
            (ein, check.same_group, check.usable, check.note, check.checked_on.isoformat()),
        )

    def findings(self) -> list[Finding]:
        """In the order the groups were drawn, so the first 30 are a random 30."""
        rows = self._connection.execute(
            "SELECT * FROM findings JOIN sample USING (ein) LEFT JOIN hand_checks USING (ein) "
            "ORDER BY position"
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
                )
                if row["same_group"]
                else None,
                found_on=dt.datetime.fromisoformat(row["found_at"]).date(),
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
    )


def _month(text: str) -> Month:
    return Month(int(text[:4]), int(text[5:]))


def _now() -> str:
    return dt.datetime.now(tz=dt.UTC).isoformat(timespec="seconds")
