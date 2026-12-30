"""Compare names that every source writes in its own way."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import NamedTuple

# Initials are one word, however they're written: "PTA", "P.T.A." or "P T A".
_WORD = re.compile(r"[A-Z](?:(?:\. ?| )[A-Z](?![\w'\u2019]))+\.?|[^\W_]+(?:['\u2019][^\W_]+)*|%")
_ADDRESS = re.compile(
    r"(?<!\S)\S+@\S+|\b(?:https?://|www\.)\S+|(?<![\w-])[\w-]+\.(?:com|org|net|info|us)\b", re.I
)
_SMALL = (
    "the", "of", "and", "for", "in", "at", "on", "to", "a", "an",
    "inc", "incorporated", "corp", "corporation", "llc", "ltd", "limited", "nfp",
)  # fmt: skip
_EVERYWHERE = {"st": "saint", "ste": "sainte", "ft": "fort", "mt": "mount", "ctr": "center"}
IN_NAMES = _EVERYWHERE | {
    "assn": "association", "assoc": "association", "fdn": "foundation", "soc": "society",
    "natl": "national", "intl": "international", "dept": "department", "org": "organization",
    "univ": "university", "hist": "historical", "vol": "volunteer", "elem": "elementary",
    "fest": "festival", "theatre": "theater", "centre": "center", "%": "percent",
}  # fmt: skip
IN_TOWNS = _EVERYWHERE | {
    "n": "north", "s": "south", "e": "east", "w": "west", "sn": "san", "mtn": "mountain",
    "pt": "point", "cty": "city", "hts": "heights", "bch": "beach", "spg": "spring",
    "spgs": "springs", "spr": "springs", "isl": "island", "is": "island", "jct": "junction",
    "vlg": "village", "vly": "valley", "pk": "park", "lk": "lake", "hbr": "harbor",
    "twp": "township", "frk": "fork", "grv": "grove", "hls": "hills", "crk": "creek",
    "rch": "ranch",
}  # fmt: skip


class _Word(NamedTuple):
    plain: str
    start: int
    end: int


def _words(text: str, spelled_out: Mapping[str, str]) -> list[_Word]:
    """The words that tell one name from another, spelled one way, and where each one stands."""
    words = []
    for match in _WORD.finditer(text):
        letters = unicodedata.normalize("NFKD", match.group())
        plain = "".join(c for c in letters.lower() if c.isalnum() or c == "%")
        spelled = [spelled_out.get(plain, plain)]
        if plain in ("us", "usa") and match.group().isupper():
            spelled = ["united", "states"]
        words += [_Word(word, match.start(), match.end()) for word in spelled if word not in _SMALL]
    return words


def key(name: str, spelled_out: Mapping[str, str] = IN_NAMES) -> str:
    """The same for every way of writing one name. Blank if there's nothing to go by.

    The IRS writes "Children's" as "CHILDREN S", and that comes out the same, too.
    """
    return "".join(word.plain for word in _words(name, spelled_out))


def find(name: str, line: str, spelled_out: Mapping[str, str] = IN_NAMES) -> str:
    """The part of a line that gives a name, even if its words are split differently.

    So "SeaGlass" is the same as "SEA GLASS", and "Garden" the same as "GARDENS". Web and email
    addresses in the line don't count, because a parked page shows its address, too.
    """
    whole = "".join(word.plain.rstrip("s") for word in _words(name, spelled_out))
    words = _words(_ADDRESS.sub(lambda match: " " * len(match.group()), line), spelled_out)
    for first, start in enumerate(words):
        joined = ""
        for word in words[first:]:
            joined += word.plain.rstrip("s")
            if joined and joined == whole:
                return line[start.start : word.end]
            if not whole.startswith(joined):
                break
    return ""
