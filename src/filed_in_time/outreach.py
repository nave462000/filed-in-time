"""Turn research about parent organizations into one draft email each.

The research is done by a person and kept in data/parents.toml, which git ignores. Each entry says
who to write to, who files for the chapters, and the page that says so.
"""

from __future__ import annotations

import datetime as dt
import tomllib
from pathlib import Path
from typing import NamedTuple

from filed_in_time import messages
from filed_in_time.messages import Sender
from filed_in_time.parents import Ranking
from filed_in_time.store import Draft, Evidence


class NotesError(Exception):
    """The research file is missing something."""


class ParentNotes(NamedTuple):
    group_number: str
    name: str
    chapters: str
    """What the parent calls them, in the plural: clubs, councils, posts."""
    who_files: str
    """One of the keys of messages.HOW_CHAPTERS_FILE."""
    recipient: str
    channel: str
    address: str
    evidence: tuple[Evidence, ...]
    note: str = ""


def load_notes(data_dir: Path) -> list[ParentNotes]:
    path = data_dir / "parents.toml"
    if not path.exists():
        raise NotesError(f"{path} doesn't exist. docs/parents.md explains what goes in it")
    entries = tomllib.loads(path.read_text("utf-8")).get("parent", [])
    return [_notes(entry) for entry in entries]


def _notes(entry: dict[str, object]) -> ParentNotes:
    values = dict(entry)
    sources = values.pop("evidence", [])
    if not isinstance(sources, list) or not sources:
        raise NotesError(f"{values.get('group_number')}: every parent needs evidence")
    evidence = tuple(
        Evidence(item["claim"], item["url"], dt.date.fromisoformat(str(item["checked"])))
        for item in sources
    )
    try:
        notes = ParentNotes(evidence=evidence, **{key: str(v) for key, v in values.items()})
    except TypeError as error:
        raise NotesError(f"{values.get('group_number')}: {error}") from None
    if notes.who_files not in messages.HOW_CHAPTERS_FILE:
        options = ", ".join(messages.HOW_CHAPTERS_FILE)
        raise NotesError(f"{notes.group_number}: who_files must be one of: {options}")
    return notes


def draft(ranking: Ranking, research: list[ParentNotes], sender: Sender) -> list[Draft]:
    """Write one email for each researched parent that still has a chapter at risk."""
    parents = {parent.group_number: parent for parent in ranking.parents}
    return [
        Draft(
            key=f"parent:{notes.group_number}",
            organization=notes.name,
            recipient=notes.recipient,
            channel=notes.channel,
            address=notes.address,
            message=messages.to_parent(
                parents[notes.group_number],
                notes.name,
                notes.chapters,
                notes.who_files,
                sender,
                ranking.as_of,
                notes.note,
            ),
            as_of=ranking.as_of,
            evidence=notes.evidence,
        )
        for notes in research
        if notes.group_number in parents
    ]
