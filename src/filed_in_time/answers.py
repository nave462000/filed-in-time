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
REVIEWED = "1f22624817952111eada3fc19c75e5d50de6f6889cc4cd3653598a3369e31546"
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


def write(
    first: Message, chosen: Sequence[str], has_gap: bool, sender: Sender, as_of: dt.date
) -> Message:
    """An answer to someone who replied to `first`, made of the chosen texts in a fixed order."""
    parts = [
        "Hello,",
        "Thank you for writing back.",
        *(text.text for key, text in TEXTS.items() if key in chosen and key != "how"),
        *([GAP] if has_gap else []),
        *([messages.INSTRUCTIONS] if "how" in chosen else []),
        messages.about_us(
            "We first wrote because of what the public IRS files dated "
            f"{messages.long_date(as_of)} show.",
            sender,
        ),
    ]
    subject = first.subject if first.subject.startswith("Re: ") else f"Re: {first.subject}"
    return Message(subject, "\n\n".join(parts) + "\n")
