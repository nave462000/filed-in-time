"""Turn research into one draft each: for parent organizations, and for single groups.

The research on parents is done by a person and kept in data/parents.toml, which git ignores. Each
entry says who to write to, who files for the chapters, and the page that says so. The research on
single groups comes from Claude, through the survey.
"""

from __future__ import annotations

import datetime as dt
import tomllib
import urllib.parse
from collections.abc import Container, Mapping
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

from filed_in_time import messages, survey
from filed_in_time.messages import Sender
from filed_in_time.pages import PageCheck
from filed_in_time.parents import Ranking
from filed_in_time.risk import Status
from filed_in_time.screening import Screen
from filed_in_time.store import REMINDER, Draft, Evidence, Finding, Sent, Standing, Subject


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


def draft_parents(
    ranking: Ranking,
    researched: list[ParentNotes],
    sender: Sender,
    screen: Screen,
    first_sent: Mapping[str, Sent] | None = None,
) -> list[Draft]:
    """Write one email for each researched parent that still has a chapter at risk.

    It doesn't name a chapter that a public authority has acted against. Given `first_sent`, the
    first messages to some of them, write reminders to those. A reminder goes to the address the
    first one really went to, which the owner may have corrected.
    """
    parents = {}
    for ranked in ranking.parents:
        if chapters := [c for c in ranked.at_risk if not screen.first_reason([c.group])]:
            parents[f"parent:{ranked.group_number}"] = replace(ranked, at_risk=chapters)
    drafts = []
    for notes in researched:
        key = f"parent:{notes.group_number}"
        if key not in parents or (first_sent is not None and key not in first_sent):
            continue
        parent, first = parents[key], first_sent[key] if first_sent is not None else None
        drafts.append(
            Draft(
                key=key + REMINDER if first else key,
                organization=notes.name,
                recipient=notes.recipient,
                channel=_channel(first.address) if first else notes.channel,
                address=first.address if first else notes.address,
                message=messages.to_parent(
                    parent,
                    notes.name,
                    notes.chapters,
                    notes.who_files,
                    sender,
                    ranking.as_of,
                    notes.note,
                    first.day if first else None,
                ),
                as_of=ranking.as_of,
                due=min(chapter.due for chapter in parent.at_risk),
                evidence=notes.evidence,
                subjects=tuple(
                    Subject(chapter.group.ein, chapter.last_filed, chapter.due)
                    for chapter in parent.at_risk
                ),
            )
        )
    return drafts


_WORST_FIRST = ("", PageCheck.MISSING, PageCheck.UNREADABLE, PageCheck.OPENS, PageCheck.FOUND)
"""What the check of a page can say. Blank means that nobody has looked."""


def draft_groups(
    findings: list[Finding],
    sender: Sender,
    standings: Mapping[str, Standing],
    left_out: Container[str],
    first_sent: Mapping[str, Sent] | None = None,
) -> list[Draft]:
    """Write one message for each group whose email address or web form a person has checked.

    `standings` say where each group stands in the newest files. One that has filed since it was
    researched gets no message, nor does one that's `left_out`, because an authority has acted
    against it. Given `first_sent`, write reminders, as for parents.
    """
    drafts = []
    for finding in findings:
        target, contact = finding.target, finding.answer["contact"]
        if not finding.holds_up or not survey.can_be_written_to(finding.answer):
            continue
        if finding.organization_key in left_out:
            continue
        standing = standings.get(target.ein)
        if not standing or (standing.status, standing.last_filed) != (
            Status.AT_RISK,
            target.last_filed,
        ):
            continue
        if standing.is_parent:
            continue  # It hears from us about its chapters, and once is enough.
        target = target._replace(as_of=standing.as_of)
        key = finding.organization_key
        if first_sent is not None and key not in first_sent:
            continue
        first = first_sent[key] if first_sent is not None else None
        name = " ".join((finding.answer["name"] or messages.tidy_name(target.name)).split())
        host = _host(contact["evidence"]["url"]) or "its website"
        # The contact comes last among the claims. Its quote and the address both have to be there.
        *others, last = finding.evidence()
        checks = (last.page_check, finding.page_checks["contact"] or "")
        evidence = (*others, last._replace(page_check=min(checks, key=_WORST_FIRST.index)))
        drafts.append(
            Draft(
                key=key + REMINDER if first else key,
                organization=name,
                recipient=contact["reaches"],
                channel=_channel(first.address) if first else contact["kind"],
                address=first.address if first else contact["value"],
                message=messages.to_group(
                    target,
                    name,
                    host,
                    sender,
                    first.day if first else None,
                ),
                as_of=target.as_of,
                due=target.due,
                evidence=evidence,
                subjects=(Subject(target.ein, target.last_filed, target.due),),
            )
        )
    return drafts


def _host(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url).hostname or "").removeprefix("www.")
    except ValueError:  # Such as "http://[garden". One bad address must not stop the others.
        return ""


def _channel(address: str) -> str:
    return "web form" if address.startswith("https://") else "email"
