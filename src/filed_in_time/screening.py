"""Leave out groups that a public authority has acted against.

The rule in risk.py is about missed forms, not wrongdoing. But some of the groups it finds have also
been barred, sanctioned or stripped of a state exemption, and nobody should hear from us then.

Being on one of these lists isn't proof of anything. In California, missed paperwork alone can lead
to it, and on the Treasury's list it can be a shared name. So who was left out, and why, stays in
the private database. Only totals are published.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Iterable, Iterator
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple

from filed_in_time import names, sources
from filed_in_time.irs import FormatError, Group


class Reason(StrEnum):
    SANCTIONED = "the US Treasury has sanctioned an organization with this name"
    ORDERED = "California's Attorney General has ordered it to stop"
    BARRED = "California's Attorney General has suspended or revoked its registration"
    REVOKED = "California has revoked its tax exemption"


class Screen(NamedTuple):
    """Everyone the lists leave out."""

    barred: dict[str | tuple[str, str, str], Reason]
    """California's Attorney General, by EIN. If the list has none, by name, town and state."""
    revoked: frozenset[tuple[str, str]]
    """California's tax board, by name and town. Its list has no EINs."""
    sanctioned: frozenset[str]
    """The Treasury, by name."""

    def reason(self, ein: str, name: str, city: str, state: str) -> Reason | None:
        """Why a group is left out, if it is."""
        plain, town = names.key(name), names.key(city, names.IN_TOWNS)
        if plain in self.sanctioned:
            return Reason.SANCTIONED
        if reason := self.barred.get(ein) or self.barred.get((plain, town, state)):
            return reason
        if state == "CA" and (plain, _cut_town(city)) in self.revoked:
            return Reason.REVOKED
        return None

    def first_reason(self, groups: Iterable[Group]) -> Reason | None:
        """Why one of these is left out, if any is."""
        reasons = (self.reason(g.ein, g.name, g.city, g.state) for g in groups)
        return next(filter(None, reasons), None)


def load(data_dir: Path) -> Screen:
    """Read the newest copy of each list."""
    files = (sources.latest(source, data_dir).path for source in sources.LISTS)
    barred, revoked, sanctioned, aliases = files
    screen = Screen(
        _barred(barred),
        frozenset(_revoked(revoked)),
        frozenset(_sanctioned(sanctioned, aliases)) - {""},
    )
    for path, entries in zip((barred, revoked, sanctioned), screen, strict=True):
        if not entries:  # Then something went wrong with it. Nobody's been cleared.
            raise FormatError(f"{path.name} doesn't name anyone to leave out")
    return screen


def _barred(path: Path) -> dict[str | tuple[str, str, str], Reason]:
    """Those that may not operate in California, except the ones that are only "delinquent".

    That status means a yearly form is missing, which is just the kind of group we want to help.
    """
    found: dict[str | tuple[str, str, str], Reason] = {}
    columns = ("FEIN", "Entity Status", "Registration Status", "Entity Name", "City", "State")
    for number, entity, registration, name, city, state in _columns(path, columns):
        ein, plain = re.sub(r"\D", "", number), names.key(name)
        if not ein.strip("0") and not plain:
            continue
        who = ein.zfill(9) if ein.strip("0") else (plain, names.key(city, names.IN_TOWNS), state)
        if entity == "Cease and Desist Order":
            found[who] = Reason.ORDERED
        elif registration in ("Suspended", "Revoked"):
            found.setdefault(who, Reason.BARRED)
    return found


def _revoked(path: Path) -> Iterator[tuple[str, str]]:
    for name, city in _columns(path, ("ENTITY NAME", "CITY")):
        if plain := names.key(name):
            yield plain, _cut_town(city)


def _cut_town(city: str) -> str:
    """The tax board cuts a town's name off after 20 letters, as in "RANCHO SANTA MARGARI"."""
    return names.key(city[:20], names.IN_TOWNS)


def _columns(path: Path, wanted: tuple[str, ...]) -> Iterator[list[str]]:
    """These columns of every row."""
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as file:
        rows = csv.DictReader(file)
        if missing := set(wanted) - set(rows.fieldnames or ()):
            raise FormatError(f"{path.name} has no column called {', '.join(sorted(missing))}")
        for row in rows:
            yield [(row[column] or "").strip() for column in wanted]


_NOT_A_PERSON_OR_SHIP = "-0-"


def _sanctioned(path: Path, aliases: Path) -> Iterator[str]:
    """Every name and alias of an organization on the Treasury's list."""
    organizations = set()
    for number, name, kind, *_ in _rows(path, 12):
        if kind.strip() == _NOT_A_PERSON_OR_SHIP:
            organizations.add(number)
            yield names.key(name)
    for number, _, _, name, _ in _rows(aliases, 5):
        if number in organizations:
            yield names.key(name)


def _rows(path: Path, width: int) -> Iterator[list[str]]:
    """The rows of a file without a header. The last one is only a mark that the file ends."""
    count = 0
    with path.open(encoding="utf-8", errors="replace", newline="") as file:
        for row in csv.reader(file):
            if len(row) == width:
                count += 1
                yield row
    if not count:
        raise FormatError(f"{path.name} has no rows with {width} columns")
