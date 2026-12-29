"""The private database of drafts and the evidence behind them.

It lives in the data folder, which git ignores.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, NamedTuple

from filed_in_time.messages import Message
from filed_in_time.research import MODEL, Reply, Target

_SCHEMA = """
CREATE TABLE IF NOT EXISTS drafts (
    id           INTEGER PRIMARY KEY,
    key          TEXT NOT NULL UNIQUE,  -- "parent:0042" or "group:000000001"
    organization TEXT NOT NULL,
    recipient    TEXT NOT NULL,         -- who it's for, such as "Legal Office"
    channel      TEXT NOT NULL CHECK (channel IN ('email', 'web form')),
    address      TEXT NOT NULL,         -- the exact email address or form it goes to
    subject      TEXT NOT NULL,
    body         TEXT NOT NULL,
    as_of        TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS evidence (
    id         INTEGER PRIMARY KEY,
    draft_id   INTEGER NOT NULL REFERENCES drafts (id) ON DELETE CASCADE,
    claim      TEXT NOT NULL,
    source_url TEXT NOT NULL,
    checked_on TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS sample (       -- groups drawn for contact research
    ein      TEXT PRIMARY KEY,
    position INTEGER NOT NULL,            -- the order they were drawn in
    target   TEXT NOT NULL                -- JSON, from the IRS files
) STRICT;

CREATE TABLE IF NOT EXISTS calls (        -- every call to Claude, whether or not it worked
    id          INTEGER PRIMARY KEY,
    ein         TEXT NOT NULL REFERENCES sample (ein),
    called_at   TEXT NOT NULL,
    model       TEXT NOT NULL,
    stop_reason TEXT NOT NULL,
    usage       TEXT NOT NULL,            -- JSON
    cost_usd    REAL NOT NULL,
    request_id  TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS findings (     -- the latest usable answer for each group
    ein         TEXT PRIMARY KEY REFERENCES sample (ein),
    answer      TEXT NOT NULL,            -- JSON, in research.ANSWER_FORMAT
    page_checks TEXT NOT NULL,            -- JSON, one result for each claim, in order
    found_at    TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS hand_checks (  -- a person's verdict after reading the sources
    ein        TEXT PRIMARY KEY REFERENCES findings (ein) ON DELETE CASCADE,
    same_group TEXT NOT NULL CHECK (same_group IN ('yes', 'no', 'unsure')),
    usable     TEXT NOT NULL CHECK (usable IN ('yes', 'no', 'unsure')),
    note       TEXT NOT NULL,
    checked_on TEXT NOT NULL
) STRICT;
"""


class Evidence(NamedTuple):
    """One thing we say about an organization, and the page that says it."""

    claim: str
    source_url: str
    checked_on: dt.date


class Draft(NamedTuple):
    key: str
    organization: str
    recipient: str
    channel: str
    address: str
    message: Message
    as_of: dt.date
    evidence: tuple[Evidence, ...] = ()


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


@contextmanager
def open_store(data_dir: Path) -> Iterator[Store]:
    data_dir.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(data_dir / "filed-in-time.sqlite3")
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(_SCHEMA)
        with connection:
            yield Store(connection)
    finally:
        connection.close()


class Store:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def save(self, drafts: Iterable[Draft]) -> None:
        """Add drafts, replacing any earlier one for the same organization."""
        for draft in drafts:
            self._connection.execute("DELETE FROM drafts WHERE key = ?", (draft.key,))
            row = self._connection.execute(
                "INSERT INTO drafts (key, organization, recipient, channel, address, subject, "
                "body, as_of) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    draft.key,
                    draft.organization,
                    draft.recipient,
                    draft.channel,
                    draft.address,
                    draft.message.subject,
                    draft.message.body,
                    draft.as_of.isoformat(),
                ),
            )
            self._connection.executemany(
                "INSERT INTO evidence (draft_id, claim, source_url, checked_on) "
                "VALUES (?, ?, ?, ?)",
                [
                    (row.lastrowid, item.claim, item.source_url, item.checked_on.isoformat())
                    for item in draft.evidence
                ],
            )

    def drafts(self) -> list[Draft]:
        rows = self._connection.execute("SELECT * FROM drafts ORDER BY id").fetchall()
        return [
            Draft(
                key=row["key"],
                organization=row["organization"],
                recipient=row["recipient"],
                channel=row["channel"],
                address=row["address"],
                message=Message(row["subject"], row["body"]),
                as_of=dt.date.fromisoformat(row["as_of"]),
                evidence=self._evidence(row["id"]),
            )
            for row in rows
        ]

    def _evidence(self, draft_id: int) -> tuple[Evidence, ...]:
        rows = self._connection.execute(
            "SELECT claim, source_url, checked_on FROM evidence WHERE draft_id = ? ORDER BY id",
            (draft_id,),
        )
        return tuple(
            Evidence(claim, url, dt.date.fromisoformat(checked)) for claim, url, checked in rows
        )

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
            )
            for row in rows
        ]


def _now() -> str:
    return dt.datetime.now(tz=dt.UTC).isoformat(timespec="seconds")
