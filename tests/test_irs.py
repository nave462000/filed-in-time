import datetime as dt
from pathlib import Path

import pytest
from conftest import CANARY
from made_up import epostcard, group, write_list, zipped

from filed_in_time import irs, sources
from filed_in_time.deadlines import Month


def test_reads_epostcards(data_dir: Path) -> None:
    count = irs.RowCount()
    path = sources.latest(sources.EPOSTCARDS, data_dir).path
    filings = {filing.ein: filing for filing in irs.read_filings(path, count)}
    assert count == irs.RowCount(read=10, unreadable=0)
    maple = filings["000000001"]
    assert maple[:4] == ("000000001", 2023, Month(2023, 12), False)
    assert maple.website == "https://mapleclub.example"
    assert filings["000000004"].terminated


@pytest.mark.parametrize(
    ("given", "website"),
    [
        ("www.club.example", "https://www.club.example"),
        ("HTTP://club.example/about us", ""),
        ("http://club.example/about", "http://club.example/about"),
        ("N/A", ""),
        ("none", ""),
        ("pat@club.example", ""),
        ("The Garden Club", ""),
    ],
)
def test_keeps_only_real_web_addresses(tmp_path: Path, given: str, website: str) -> None:
    path = zipped(tmp_path / "x.zip", epostcard(field_8=given))
    assert [filing.website for filing in irs.read_filings(path)] == [website]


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
    with pytest.raises(irs.FormatError, match="SORT_NAME, CITY, STATE"):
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
    assert groups["000000017"].recognized == Month(2023, 6)


def test_keeps_a_group_whose_recognition_date_has_no_month(tmp_path: Path) -> None:
    """The real list has one like this, and it's a parent organization."""
    path = tmp_path / "list.csv"
    path.write_text(
        "EIN,NAME,SORT_NAME,CITY,STATE,GROUP,AFFILIATION,FILING_REQ_CD,TAX_PERIOD,RULING,NTEE_CD,"
        "ACCT_PD\n000000001,OLD PARENT,,FRESNO,CA,0212,6,01,202605,190900,,05\n"
    )
    assert [group.recognized for group in irs.read_groups([path])] == [Month(1909, 1)]


def test_reads_the_month_in_which_tax_years_end_now(tmp_path: Path) -> None:
    """The archived lists drop its zero in front, and write "NA" for a blank."""
    path = write_list(tmp_path, sources.ACTIVE_LIST[0], "2026-12-07", [group(1)])
    header, row = path.read_text().splitlines()
    for text, month in (("12", 12), ("08", 8), ("8", 8), ("NA", 0), ("", 0), ("00", 0), ("13", 0)):
        path.write_text(f"{header}\n{row}{text}\n")
        assert [group.tax_year_ends_in for group in irs.read_groups([path])] == [month], text


def test_reads_every_loss_of_status(data_dir: Path) -> None:
    path = sources.latest(sources.REVOCATIONS, data_dir).path
    revocations = list(irs.read_revocations(path))
    assert ("000000011", dt.date(2026, 5, 15), None) in revocations
    assert ("000000016", dt.date(2026, 5, 15), dt.date(2026, 9, 20)) in revocations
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
    rows = ("|".join(["1", *[""] * 8, listed, "", back]) for back in ("", "01-JUN-2020"))
    path = zipped(tmp_path / "x.zip", "\n".join(rows))
    # Only the dates of losses are wrong.
    expected = [("000000001", actual, None), ("000000001", actual, dt.date(2020, 6, 1))]
    assert list(irs.read_revocations(path)) == expected


@pytest.mark.parametrize("ein", ["", "12345678X", "1234567890", "00-0000001"])
def test_rejects_anything_that_is_not_an_ein(tmp_path: Path, ein: str) -> None:
    path = zipped(tmp_path / "x.zip", epostcard(ein))
    with pytest.raises(irs.FormatError):
        list(irs.read_filings(path))
