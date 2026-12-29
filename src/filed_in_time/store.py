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
from pathlib import Path
from typing import Any, NamedTuple

from filed_in_time import messages
from filed_in_time.messages import Message, Sender
from filed_in_time.research import MODEL, Reply, Target, claims

_VERSION = 1
_SCHEMA = """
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
"""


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
        if not tables:
            connection.executescript(f"{_SCHEMA} PRAGMA user_version = {_VERSION};")
        elif version != _VERSION:
            raise StoreError(f"{path} was made by another version of this program. Move it aside")
        with connection:
            yield Store(connection)
    finally:
        connection.close()


class Store:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    # Drafts

    def save(self, drafts: Iterable[Draft]) -> int:
        """Add drafts, replacing earlier ones. Returns how many it left alone.

        A draft the owner has edited or decided on is never overwritten.
        """
        kept = 0
        for draft in drafts:
            earlier = self.draft(draft.key)
            if earlier and (earlier.edited or self.decision(earlier)):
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
        )

    def edit(self, key: str, address: str, message: Message) -> None:
        """Save the owner's own wording. An approval of the old wording no longer applies."""
        self._connection.execute(
            "UPDATE drafts SET address = ?, subject = ?, body = ?, edited = 1 WHERE key = ?",
            (address, message.subject, message.body, key),
        )

    def sign(self, sender: Sender) -> None:
        """Fill in the sender wherever a draft is still missing one."""
        for blank, value in zip(messages.UNKNOWN_SENDER, sender, strict=True):
            self._connection.execute(
                "UPDATE drafts SET body = replace(body, ?, ?)",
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

    def approved(self) -> list[Draft]:
        """The only drafts that may ever be sent: approved exactly as they are, and still sound."""
        return [
            draft
            for draft in self.drafts()
            if (decision := self.decision(draft))
            and decision.verdict == "approved"
            and not draft.problems()
        ]

    # Research

    def save_sample(self, targets: Iterable[Target]) -> None:
        self._connection.executemany(
            "INSERT INTO sample (ein, position, target) VALUES (?, ?, ?)",
            [(target.ein, i, target.to_json()) for i, target in enumerate(targets, 1)],
        )

    def sample(self) -> list[Target]:
        rows = self._connection.execute("SELECT target FROM sample ORDER BY position")
        return [Target.from_json(row["target"]) for row in rows]

    def record_call(self, target: Target, reply: Reply) -> None:
        """Log a call to Claude and save at once, so money spent is never forgotten."""
        self._connection.execute(
            "INSERT INTO calls (ein, called_at, model, stop_reason, usage, cost_usd, request_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                target.ein,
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
        return [row["cost_usd"] for row in self._connection.execute("SELECT cost_usd FROM calls")]

    def spent(self) -> float:
        return sum(self.costs())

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


def _now() -> str:
    return dt.datetime.now(tz=dt.UTC).isoformat(timespec="seconds")
