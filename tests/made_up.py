"""Build made-up records, and IRS files that hold them."""

from __future__ import annotations

import csv
import datetime as dt
import io
import os
import zipfile
from collections.abc import Collection, Iterable, Sequence
from pathlib import Path

from filed_in_time import sources
from filed_in_time.deadlines import Month
from filed_in_time.irs import Group
from filed_in_time.sources import Source

TODAY = dt.date(2026, 12, 29)
MAY = dt.date(2027, 5, 17)
LOST = dt.date(2026, 5, 15)
DECEMBER_2023 = Month(2023, 12)


def group(number: int = 1, **changes: object) -> Group:
    """A small independent group in California that last filed for 2023."""
    usual = Group(
        ein=f"{number:09d}",
        name=f"EXAMPLE GROUP {number}",
        chapter="",
        city="OAKLAND",
        state="CA",
        group_number="0000",
        affiliation="3",
        filing_code="02",
        last_return=Month(2023, 12),
        recognized=Month(2010, 3),
    )
    return usual._replace(**changes)  # type: ignore[arg-type]


def chapter(number: int, parent: str = "0042", **changes: object) -> Group:
    values: dict[str, object] = {
        "chapter": f"{number} EXAMPLE",
        "affiliation": "9",
        "group_number": parent,
    }
    return group(number, **(values | changes))


def head_office(number: int, parent: str = "0042", **changes: object) -> Group:
    """One that's up to date itself."""
    usual = {"chapter": "", "affiliation": "6", "last_return": Month(2025, 12)}
    return chapter(number, parent, **(usual | changes))


def write_irs_files(
    data_dir: Path,
    *,
    now: Sequence[Group] = (),
    last_filed: dict[int, Month] | None = None,
    then: Sequence[Group] = (),
    lost: Iterable[int] = (),
    got_it_back: Collection[int] = (),
    published: tuple[str, str] = ("2026-12-07", "2026-12-24"),
    barred: dict[int, str] | None = None,
    closed: Collection[int] = (),
) -> Path:
    """Write today's list, the e-Postcards, last January's list and the revocations.

    `barred` gives the status of some groups with California's Attorney General. The other lists of
    who's left out hold only organizations that don't exist.
    """
    write_lists(data_dir, barred or {}, checked=published[1])
    write_list(data_dir, sources.ACTIVE_LIST[0], published[0], now)
    for region in sources.ACTIVE_LIST[1:]:
        write_list(data_dir, region, published[0], ())
    write_list(data_dir, sources.ACTIVE_LIST_JANUARY_2026, "2026-01-01", then)
    _write_zip(
        data_dir,
        sources.EPOSTCARDS,
        published[1],
        [
            epostcard(f"{n:09d}", end, field_5="T" if n in closed else "F")
            for n, end in (last_filed or {}).items()
        ],
    )
    _write_zip(
        data_dir,
        sources.REVOCATIONS,
        "2026-12-08",
        [f"{n:09d}{'|' * 9}15-MAY-2026||{'16-JUN-2026' if n in got_it_back else ''}" for n in lost],
    )
    return data_dir


def write_lists(
    data_dir: Path,
    barred: dict[int, str],
    revoked: Sequence[tuple[str, str]] = (),
    sanctioned: Sequence[str] = (),
    aliases: Sequence[str] = (),
    published: str = "2026-12-16",
    checked: str = "",
    barred_by_name: Sequence[tuple[str, str, str, str]] = (),
    excluded: Sequence[str] = (),
    from_health_care: Sequence[str] = (),
) -> None:
    """Write the lists of groups that a public authority has acted against.

    `checked` is the day we last looked for newer ones. If blank, it's the day they're from.
    `barred_by_name` has entries without a tax ID: the name, city, state and status. `aliases` and
    `excluded` are other names of made-up organizations.
    """
    order = "Cease and Desist Order"

    def entry(status: str, ein: str, *name_and_place: str) -> Sequence[str]:
        both = (order, "") if status == order else ("Listed", status)
        return (*both, "CT0000001", ein, *name_and_place)

    rows: dict[Source, list[Sequence[str]]] = {
        sources.BARRED_IN_CALIFORNIA: [
            ("Entity Status", "Registration Status", "Registration Number", "FEIN", "Entity Name",
             "City", "State"),
            entry("Suspended", "", "", "", ""),
            entry("Suspended", "00-0999999", "MADE UP SUSPENDED CLUB", "FRESNO", "CA"),
            *(
                entry(status, f"{f'{number:09d}'[:2]}-{f'{number:09d}'[2:]}", "ANY", "FRESNO", "CA")
                for number, status in barred.items()
            ),
            *(entry(status, "", *who) for *who, status in barred_by_name),
        ],
        sources.REVOKED_IN_CALIFORNIA: [
            ("ENTITY ID", "ENTITY NAME", "CITY", "REVOCATION STATUS DATE"),
            ("8000000", "MADE UP REVOKED CLUB", f"{'FRESNO':<20}", "05/16/2024"),
            *(("8000001", name, f"{city[:20]:<20}", "05/16/2024") for name, city in revoked),
        ],
        sources.SANCTIONED: [
            ("_id", "source", "type", "name", "alt_names", "ids"),
            *(("1", "Treasury Department", "Entity", name, "", "") for name in sanctioned),
            ("2", "Bureau of Industry and Security", "", "MADE UP TRADING CO", "; ".join(aliases),
             "US FEIN, 00-0888888; Registration Number, 00-0777777, PA"),
            ("3", "Treasury Department", "Individual", "PERSON, Made Up", "MADE UP PERSONS CLUB",
             "US FEIN, 00-0666666"),
        ],
        sources.EXCLUDED: [
            ("Classification", "Name", "Last", "City", "State / Province", "Cross-Reference"),
            ("Firm", "Made Up Contractors LLC", "", "Reno", "NV",
             f"(also {', '.join(excluded)})" if excluded else ""),
            ("Individual", "", "Person", "Reno", "NV", "(also MADE UP PERSONS CLUB)"),
        ],
        sources.EXCLUDED_FROM_HEALTH_CARE: [
            ("LASTNAME", "FIRSTNAME", "BUSNAME", "CITY", "STATE"),
            ("PERSON", "MADE UP", "", "RENO", "NV"),
            *(("", "", name, "RENO", "NV") for name in ("MADE UP CLINIC", *from_health_care)),
        ],
    }  # fmt: skip
    for source, content in rows.items():
        path = data_dir / source.folder / source.name / published / source.filename
        path.parent.mkdir(parents=True, exist_ok=True)
        text = io.StringIO()
        csv.writer(text).writerows(content)
        if path.suffix == ".ZIP":
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("exclusions.CSV", text.getvalue())
        else:
            starts_with_a_mark = "california" in source.name
            path.write_text(text.getvalue(), "utf-8-sig" if starts_with_a_mark else "utf-8")
        noon = dt.datetime.fromisoformat(f"{checked or published}T12:00:00+00:00").timestamp()
        os.utime(path, (noon, noon))


def epostcard(ein: str = "000000001", end: Month = DECEMBER_2023, **changes: str) -> str:
    """A raw row of the e-Postcard file. `field_3="X"` changes the third column."""
    fields = [ein, str(end.year), "NAME", "T", "F", "", f"{end.month:02d}-28-{end.year}"]
    fields += [""] * 19
    for column, value in changes.items():
        fields[int(column.removeprefix("field_")) - 1] = value
    return "|".join(fields)


def zipped(path: Path, text: str) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("data.txt", text.encode("latin-1"))
    return path


def _target(data_dir: Path, source: Source, published: str) -> Path:
    path = data_dir / "irs" / source.name / published / source.filename
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _write_zip(data_dir: Path, source: Source, published: str, rows: list[str]) -> None:
    zipped(_target(data_dir, source, published), "\n".join(rows))


def write_list(data_dir: Path, source: Source, published: str, groups: Sequence[Group]) -> Path:
    path = _target(data_dir, source, published)

    def month(value: Month | None) -> str:
        return f"{value.year}{value.month:02d}" if value else ""

    with path.open("w", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(
            [
                "EIN",
                "NAME",
                "SORT_NAME",
                "CITY",
                "STATE",
                "GROUP",
                "AFFILIATION",
                "FILING_REQ_CD",
                "TAX_PERIOD",
                "RULING",
                "NTEE_CD",
                "ACCT_PD",
            ]
        )
        for g in groups:
            writer.writerow(
                (
                    g.ein, g.name, g.chapter, g.city, g.state, g.group_number, g.affiliation,
                    g.filing_code, month(g.last_return), month(g.recognized), g.category,
                    g.tax_year_ends_in or "",
                )
            )  # fmt: skip
    return path
