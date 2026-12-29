"""Build made-up records, and IRS files that hold them."""

from __future__ import annotations

import csv
import datetime as dt
import zipfile
from collections.abc import Iterable, Sequence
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
        recognized=2010,
    )
    return usual._replace(**changes)  # type: ignore[arg-type]


def chapter(number: int, parent: str = "0042", **changes: object) -> Group:
    values: dict[str, object] = {
        "chapter": f"{number} EXAMPLE",
        "affiliation": "9",
        "group_number": parent,
    }
    return group(number, **(values | changes))


def write_irs_files(
    data_dir: Path,
    *,
    now: Sequence[Group] = (),
    last_filed: dict[int, Month] | None = None,
    then: Sequence[Group] = (),
    lost: Iterable[int] = (),
    published: tuple[str, str] = ("2026-12-07", "2026-12-24"),
) -> Path:
    """Write today's list, the e-Postcards, last January's list and the revocations."""
    write_list(data_dir, sources.ACTIVE_LIST[0], published[0], now)
    for region in sources.ACTIVE_LIST[1:]:
        write_list(data_dir, region, published[0], ())
    write_list(data_dir, sources.ACTIVE_LIST_JANUARY_2026, "2026-01-01", then)
    _write_zip(
        data_dir,
        sources.EPOSTCARDS,
        published[1],
        [epostcard(f"{n:09d}", end) for n, end in (last_filed or {}).items()],
    )
    _write_zip(
        data_dir,
        sources.REVOCATIONS,
        "2026-12-08",
        ["|".join([f"{n:09d}", *[""] * 8, "15-MAY-2026", "", ""]) for n in lost],
    )
    return data_dir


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
            ]
        )
        for g in groups:
            writer.writerow(
                (
                    g.ein, g.name, g.chapter, g.city, g.state, g.group_number, g.affiliation,
                    g.filing_code, month(g.last_return), f"{g.recognized or 0}01", g.category,
                )
            )  # fmt: skip
    return path
