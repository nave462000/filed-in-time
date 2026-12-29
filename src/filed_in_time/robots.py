"""What a site lets programs open, as its robots.txt says.

Python has a reader for these files, but what it makes of one depends on its version. This follows
the standard, RFC 9309: all the rules for "*" count, the most specific one wins, and a path can have
"*" and "$" in it.
"""

from __future__ import annotations

import contextlib
import urllib.parse
from typing import NamedTuple

_LONGEST = 500 * 1024
"""How much of the file counts. The standard asks for at least this much."""
_LONGEST_PATH = 2_000
"""How much of a path is compared, so that no site can keep us busy with endless ones."""


class Rules(NamedTuple):
    paths: tuple[tuple[str, bool], ...] = ()
    """Each path that has a rule, and whether it's open. The most specific come first."""
    delay: float = 0.0
    """The seconds it wants between two pages."""
    lists: tuple[str, ...] = ()
    """Where it keeps lists of its pages."""

    def allow(self, url: str) -> bool:
        parts = urllib.parse.urlsplit(url)
        path = f"{parts.path or '/'}{'?' if parts.query else ''}{parts.query}"
        path = _plain(path[:_LONGEST_PATH])
        return next((is_open for rule, is_open in self.paths if _matches(rule, path)), True)


def parse(text: str) -> Rules:
    """Read the rules for every program. We have no name of our own that a site could know."""
    paths, delay, lists = [], 0.0, []
    for_us = in_names = False
    for line in text[:_LONGEST].splitlines():
        key, _, value = line.partition("#")[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            # Several names in a row share the rules that follow them.
            for_us = value == "*" or (for_us and in_names)
        elif key == "sitemap":
            lists.append(value)
        elif for_us and key in ("allow", "disallow") and value:
            paths.append((_plain(value), key == "allow"))
        elif for_us and key == "crawl-delay":
            with contextlib.suppress(ValueError):
                delay = max(delay, float(value))
        if key and key != "sitemap":  # That line stands by itself, wherever it is.
            in_names = key == "user-agent"
    # On a tie, the open one wins.
    paths.sort(key=lambda rule: (len(rule[0]), rule[1]), reverse=True)
    return Rules(tuple(paths), delay, tuple(lists))


def _plain(path: str) -> str:
    """The same for two ways of writing a path, such as "/a b" and "/a%20b"."""
    return urllib.parse.unquote(path)


def _matches(rule: str, path: str) -> bool:
    """Whether a path starts the way a rule says. "*" stands for anything, and "$" for the end."""
    to_the_end = rule.endswith("$")
    first, *others = rule.removesuffix("$").split("*")
    if not path.startswith(first):
        return False
    if not others:
        return not to_the_end or path == first
    at = len(first)
    *middle, last = others
    for part in middle:
        found = path.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    if to_the_end:
        return path.endswith(last) and len(path) - len(last) >= at
    return path.find(last, at) >= 0
