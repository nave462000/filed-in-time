"""Turn research into one draft each: for parent organizations, and for single groups.

The research on parents is done by a person and kept in data/parents.toml, which git ignores. Each
entry says who to write to, who files for the chapters, and the page that says so. The research on
single groups comes from Claude, through the survey.
"""

from __future__ import annotations

import datetime as dt
import tomllib
import urllib.parse
from pathlib import Path
from typing import NamedTuple

from filed_in_time import messages, survey
from filed_in_time.messages import Sender
from filed_in_time.parents import Ranking
from filed_in_time.store import Draft, Evidence, Finding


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


def draft_parents(ranking: Ranking, researched: list[ParentNotes], sender: Sender) -> list[Draft]:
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
            due=min(chapter.due for chapter in parents[notes.group_number].at_risk),
            evidence=notes.evidence,
        )
        for notes in researched
        if notes.group_number in parents
    ]


def draft_groups(findings: list[Finding], sender: Sender) -> list[Draft]:
    """Write one message for each group with a usable email address or web form."""
    drafts = []
    for finding in findings:
        target, contact = finding.target, finding.answer["contact"]
        if not survey.is_usable(finding.answer) or contact["kind"] not in ("email", "web form"):
            continue
        name = " ".join((finding.answer["name"] or messages.tidy_name(target.name)).split())
        host = urllib.parse.urlsplit(contact["evidence"]["url"]).hostname or "its website"
        # The contact comes last among the claims. What matters is whether it's on the page itself.
        *others, last = finding.evidence()
        evidence = (*others, last._replace(page_check=finding.page_checks["contact"] or ""))
        drafts.append(
            Draft(
                key=f"group:{target.ein}",
                organization=name,
                recipient=contact["reaches"],
                channel=contact["kind"],
                address=contact["value"],
                message=messages.to_group(target, name, host.removeprefix("www."), sender),
                as_of=target.as_of,
                due=target.due,
                evidence=evidence,
            )
        )
    return drafts
