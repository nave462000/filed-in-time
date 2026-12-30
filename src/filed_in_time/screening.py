"""Leave out groups that a public authority has acted against.

The rule in risk.py is about missed forms, not wrongdoing. But some of the groups it finds have also
been barred, sanctioned or stripped of a state exemption, and nobody should hear from us then.

Being on one of these lists isn't proof of anything. In California, missed paperwork alone can lead
to it, and the federal lists go by name, so a match can be a namesake in another state. In doubt, a
group is left out. Who that was, and why, stays in the private database. Only totals are published.
"""

from __future__ import annotations

import contextlib
import csv
import io
import re
import zipfile
from collections.abc import Iterable, Iterator
from enum import StrEnum
from importlib import resources
from pathlib import Path
from typing import NamedTuple, TextIO

from filed_in_time import names, sources
from filed_in_time.irs import FormatError, Group


class Reason(StrEnum):
    """Why a group is left out, with the most serious reason first."""

    SANCTIONED = "the US government has sanctioned or restricted an organization with this name"
    EXCLUDED = "a federal agency has suspended or barred an organization with this name"
    ORDERED = "California's Attorney General has ordered it to stop"
    BARRED = "California's Attorney General has suspended or revoked its registration"
    REVOKED = "California has revoked its tax exemption"
    DELINQUENT = "it may not operate in California until its yearly paperwork is complete"
    OWN_LIST = "it's on the owner's own list"


class Screen(NamedTuple):
    """Everyone the lists leave out."""

    barred: dict[str | tuple[str, str, str], Reason]
    """California's Attorney General, by EIN. If the list has none, by name, town and state."""
    revoked: frozenset[tuple[str, str]]
    """California's tax board, by name and town. Its list has no EINs."""
    sanctioned: frozenset[str]
    """The Treasury, State and Commerce departments, by name, and by EIN where they give it."""
    excluded: frozenset[str]
    """Any federal agency, by name."""
    own: frozenset[str] = frozenset()
    """The owner's own list, by EIN."""

    def reason(self, ein: str, name: str, city: str, state: str) -> Reason | None:
        """Why a group is left out, if it is. The most serious of several reasons counts."""
        plain, town = names.key(name), names.key(city, names.IN_TOWNS)
        found = {self.barred.get(ein), self.barred.get((plain, town, state))}
        if plain in self.sanctioned or ein in self.sanctioned:
            found.add(Reason.SANCTIONED)
        if plain in self.excluded:
            found.add(Reason.EXCLUDED)
        if state == "CA" and (plain, _cut_town(city)) in self.revoked:
            found.add(Reason.REVOKED)
        if ein in self.own:
            found.add(Reason.OWN_LIST)
        return next((reason for reason in Reason if reason in found), None)

    def first_reason(self, groups: Iterable[Group]) -> Reason | None:
        """Why one of these is left out, if any is."""
        reasons = (self.reason(g.ein, g.name, g.city, g.state) for g in groups)
        return next(filter(None, reasons), None)


def load(data_dir: Path) -> Screen:
    """Read the newest copy of each list, and the owner's own."""
    paths = [sources.latest(source, data_dir).path for source in sources.LISTS]
    barred, revoked, sanctioned, excluded, from_health_care = paths
    found = (
        _barred(barred),
        frozenset(_revoked(revoked)),
        frozenset(_sanctioned(sanctioned)) - {""},
        frozenset(_excluded(excluded)) - {""},
        frozenset(_excluded_from_health_care(from_health_care)) - {""},
    )
    for path, entries in zip(paths, found, strict=True):
        if not entries:  # Then something went wrong with it. Nobody's been cleared.
            raise FormatError(f"{path.name} doesn't name anyone to leave out")
    return Screen(
        barred=found[0],
        revoked=found[1],
        sanctioned=found[2] | {names.key(name) for name in TERRORISM},
        excluded=found[3] | found[4],
        own=frozenset(_own_list(own_list(data_dir))),
    )


_TERRORISM_LISTS = resources.files("filed_in_time").joinpath("terrorism_lists.txt")
TERRORISM = tuple(
    line
    for line in _TERRORISM_LISTS.read_text("utf-8").splitlines()
    if line and not line.startswith("#")
)
"""Everyone on two short lists that hardly change. The rest are among the sanctioned."""


def own_list(data_dir: Path) -> Path:
    """Where the owner can keep a list of their own, of groups they'd rather not write to."""
    return data_dir / "leave-out.txt"


def _own_list(path: Path) -> Iterator[str]:
    """The tax ID at the start of each line. What comes after it is only a note."""
    if not path.exists():
        return
    for number, line in enumerate(path.read_text("utf-8-sig").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        ein = re.match(r"\s*(\d\d-?\d{7})\b", line)
        if ein is None:
            raise FormatError(f"{path}, line {number}: it has to start with a tax ID")
        yield ein[1].replace("-", "")


def _barred(path: Path) -> dict[str | tuple[str, str, str], Reason]:
    """Every charity that may not operate in California, and why.

    Those that are neither suspended nor revoked are "delinquent": yearly paperwork is missing.
    """
    found: dict[str | tuple[str, str, str], Reason] = {}
    columns = ("FEIN", "Entity Status", "Registration Status", "Entity Name", "City", "State")
    for number, entity, registration, name, city, state in _columns(path, columns):
        ein, plain = re.sub(r"\D", "", number), names.key(name)
        if not ein.strip("0") and not plain:
            continue
        who = ein.zfill(9) if ein.strip("0") else (plain, names.key(city, names.IN_TOWNS), state)
        if entity == "Cease and Desist Order":
            reason = Reason.ORDERED
        elif registration in ("Suspended", "Revoked"):
            reason = Reason.BARRED
        else:
            reason = Reason.DELINQUENT
        # There's an entry for each registration a group ever had. The most serious one counts.
        found[who] = min(reason, found.get(who, reason), key=list(Reason).index)
    return found


def _revoked(path: Path) -> Iterator[tuple[str, str]]:
    for name, city in _columns(path, ("ENTITY NAME", "CITY")):
        if plain := names.key(name):
            yield plain, _cut_town(city)


def _cut_town(city: str) -> str:
    """The tax board cuts a town's name off after 20 letters, as in "RANCHO SANTA MARGARI"."""
    return names.key(city[:20], names.IN_TOWNS)


def _sanctioned(path: Path) -> Iterator[str]:
    """Every name and alias of an organization the US has sanctions or export limits on."""
    for kind, name, aliases, ids in _columns(path, ("type", "name", "alt_names", "ids")):
        if kind not in ("Individual", "Vessel", "Aircraft"):
            yield from map(names.key, (name, *aliases.split("; ")))
            yield from (ein.replace("-", "") for ein in re.findall(r"\bUS FEIN, ([\d-]+)", ids))


def _excluded(path: Path) -> Iterator[str]:
    """Every name of an organization that a federal agency has suspended or barred."""
    for kind, name, others in _columns(path, ("Classification", "Name", "Cross-Reference")):
        if kind not in ("Individual", "Vessel"):
            also = re.search(r"\(also (.*)\)", others)
            yield from map(names.key, (name, *(also[1].split(", ") if also else ())))


def _excluded_from_health_care(path: Path) -> Iterator[str]:
    """Everyone barred from Medicare and the like. Most are people, and have no business name."""
    return (names.key(name) for (name,) in _columns(path, ("BUSNAME",)))


def _columns(path: Path, wanted: tuple[str, ...]) -> Iterator[list[str]]:
    """These columns of every row."""
    with _opened(path) as file:
        rows = csv.DictReader(file)
        if missing := set(wanted) - set(rows.fieldnames or ()):
            raise FormatError(f"{path.name} has no column called {', '.join(sorted(missing))}")
        for row in rows:
            yield [(row[column] or "").strip() for column in wanted]


@contextlib.contextmanager
def _opened(path: Path) -> Iterator[TextIO]:
    """A list as text. One of them comes in a zip file."""
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive, archive.open(archive.namelist()[0]) as raw:
            yield io.TextIOWrapper(raw, "utf-8-sig", errors="replace", newline="")
    else:
        with path.open(encoding="utf-8-sig", errors="replace", newline="") as file:
            yield file
