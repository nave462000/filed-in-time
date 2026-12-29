import datetime as dt
import zipfile
from pathlib import Path

import pytest
from conftest import CANARY

from filed_in_time import irs, sources
from filed_in_time.deadlines import Month


def zipped(path: Path, text: str) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("data.txt", text.encode("latin-1"))
    return path


def epostcard(ein: str = "000000001", **changes: str) -> str:
    fields = [ein, "2023", "NAME", "T", "F", "01-01-2023", "12-31-2023", *[""] * 19]
    for column, value in changes.items():
        fields[int(column.removeprefix("field_")) - 1] = value
    return "|".join(fields)


def test_reads_epostcards(data_dir: Path) -> None:
    count = irs.RowCount()
    path = sources.latest(sources.EPOSTCARDS, data_dir).path
    filings = {filing.ein: filing for filing in irs.read_filings(path, count)}
    assert count == irs.RowCount(read=10, unreadable=0)
    assert filings["000000001"] == ("000000001", 2023, Month(2023, 12), False)
    assert filings["000000004"].terminated


def test_a_stray_pipe_after_the_columns_we_use_does_no_harm(data_dir: Path) -> None:
    path = sources.latest(sources.EPOSTCARDS, data_dir).path
    filings = {filing.ein: filing for filing in irs.read_filings(path)}
    assert filings["000000008"].year_end == Month(2023, 9)


def test_a_stray_pipe_in_the_name_is_skipped_and_counted(tmp_path: Path) -> None:
    good = "\n".join(epostcard(f"{n:09d}") for n in range(20_000))
    shifted = epostcard(field_3="FRIENDS|NEIGHBORS")
    count = irs.RowCount()
    path = zipped(tmp_path / "x.zip", f"{good}\n{shifted}\n")
    assert len(list(irs.read_filings(path, count))) == 20_000
    assert count == irs.RowCount(read=20_000, unreadable=1)


def test_a_changed_layout_stops_the_run_without_quoting_the_row(tmp_path: Path) -> None:
    path = zipped(tmp_path / "x.zip", f"000000001|2023|{CANARY}\n" * 5)
    with pytest.raises(irs.FormatError) as error:
        list(irs.read_filings(path))
    assert "5 rows of 5 are unreadable" in str(error.value)
    assert CANARY not in str(error.value)


def test_a_missing_column_stops_the_run(tmp_path: Path) -> None:
    path = tmp_path / "list.csv"
    path.write_text("EIN,NAME\n1,X\n")
    with pytest.raises(irs.FormatError, match="STATE, GROUP"):
        list(irs.read_groups([path]))


def test_the_irs_list_and_the_archive_read_the_same(data_dir: Path) -> None:
    """The archive drops leading zeros, quotes everything and writes NA for a blank."""
    archive = sources.latest(sources.ACTIVE_LIST_JANUARY_2026, data_dir).path
    groups = {group.ein: group for group in irs.read_groups([archive])}
    chapter = groups["000000016"]
    assert chapter.group_number == "0042"
    assert chapter.is_chapter
    assert chapter.is_small
    assert chapter.last_return == Month(2022, 12)
    assert groups["000000017"].last_return is None
    assert groups["000000017"].recognized == 2023


def test_keeps_a_group_whose_recognition_date_has_no_month(tmp_path: Path) -> None:
    """The real list has one like this, and it's a parent organization."""
    path = tmp_path / "list.csv"
    path.write_text(
        "EIN,STATE,GROUP,AFFILIATION,FILING_REQ_CD,TAX_PERIOD,RULING\n"
        "000000001,CA,0212,6,01,202605,190900\n"
    )
    assert [group.recognized for group in irs.read_groups([path])] == [1909]


def test_reads_every_loss_of_status(data_dir: Path) -> None:
    path = sources.latest(sources.REVOCATIONS, data_dir).path
    revocations = list(irs.read_revocations(path))
    assert ("000000011", dt.date(2026, 5, 15), False) in revocations
    assert ("000000016", dt.date(2026, 5, 15), True) in revocations
    assert len(revocations) == 7


@pytest.mark.parametrize(
    ("listed", "actual"),
    [
        ("31-MAR-2020", dt.date(2020, 3, 31)),
        ("01-APR-2020", dt.date(2020, 7, 15)),
        ("15-MAY-2020", dt.date(2020, 7, 15)),
        ("14-JUL-2020", dt.date(2020, 7, 15)),
        ("15-JUL-2020", dt.date(2020, 7, 15)),
        ("15-MAY-2021", dt.date(2021, 5, 15)),
    ],
)
def test_corrects_the_2020_dates_the_irs_says_are_wrong(
    tmp_path: Path, listed: str, actual: dt.date
) -> None:
    row = "|".join(["1", *[""] * 8, listed, "", ""])
    path = zipped(tmp_path / "x.zip", row)
    assert list(irs.read_revocations(path)) == [("000000001", actual, False)]


@pytest.mark.parametrize("ein", ["", "12345678X", "1234567890", "00-0000001"])
def test_rejects_anything_that_is_not_an_ein(tmp_path: Path, ein: str) -> None:
    path = zipped(tmp_path / "x.zip", epostcard(ein))
    with pytest.raises(irs.FormatError):
        list(irs.read_filings(path))
