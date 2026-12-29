"""The private database of drafts and the evidence behind them.

It lives in the data folder, which git ignores.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

from filed_in_time.messages import Message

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
