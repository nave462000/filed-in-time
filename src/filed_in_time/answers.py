"""Answer someone who wrote back, using only texts that were checked against irs.gov.

The texts are in reviewed_answers.toml. Someone picks which ones fit, and this puts them together.
"""

from __future__ import annotations

import datetime as dt
import tomllib
from collections.abc import Sequence
from importlib import resources
from typing import NamedTuple

from filed_in_time import messages
from filed_in_time.messages import Message, Sender

_FILE = resources.files("filed_in_time").joinpath("reviewed_answers.toml").read_text("utf-8")
REVIEWED = "e041c87916eb01b5ffb4b91e102753afda7a11d6d137c05fb7893b6e0c127d0c"
"""The SHA-256 of reviewed_answers.toml as last checked against irs.gov. A test compares them."""

GAP = "[Your own answer to the rest goes here, or delete this line.]"
"""Stands where no reviewed text fits. A message can't be approved while it's there."""


class Text(NamedTuple):
    when: str
    """What someone has to raise for this text to fit."""
    text: str
    checked_against: Sequence[str]
    """The irs.gov pages that back it."""


TEXTS = {
    "how": Text(
        "They ask how to file, or what to do next",
        messages.INSTRUCTIONS,
        ["https://www.irs.gov/990n"],
    ),
    **{
        key: Text(entry["when"], entry["text"].strip(), entry["checked_against"])
        for key, entry in tomllib.loads(_FILE).items()
    },
}


NOT_FOR_OFFICES = frozenset(
    {"cost", "filed", "trouble", "file_for_us", "closed", "parent_files", "address", "lost"}
)
"""These say what to do about an e-Postcard, or leave out what happens to a group exemption."""


def write(
    first: Message,
    chosen: Sequence[str],
    has_gap: bool,
    sender: Sender,
    as_of: dt.date,
    to_office: bool = False,
) -> Message:
    """An answer to someone who replied to `first`, made of the chosen texts in a fixed order.

    `to_office` says whether they've heard from us about their head office's own status since. Then
    a text that doesn't fit leaves a gap for the owner's own words.
    """
    to_office = to_office or messages.is_about_the_office(first)
    if to_office:
        has_gap = has_gap or not NOT_FOR_OFFICES.isdisjoint(chosen)
        chosen = [key for key in chosen if key not in NOT_FOR_OFFICES]
    steps = messages.OFFICE_INSTRUCTIONS if to_office else messages.INSTRUCTIONS
    parts = [
        "Hello,",
        "Thank you for writing back.",
        *(text.text for key, text in TEXTS.items() if key in chosen and key != "how"),
        *([GAP] if has_gap else []),
        *([steps] if "how" in chosen else []),
        messages.about_us(
            "We first wrote because of what the public IRS files dated "
            f"{messages.long_date(as_of)} show.",
            sender,
        ),
    ]
    subject = first.subject if first.subject.startswith("Re: ") else f"Re: {first.subject}"
    return Message(subject, "\n\n".join(parts) + "\n")
