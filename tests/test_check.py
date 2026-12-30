"""What someone hears about their own groups."""

from __future__ import annotations

import datetime as dt
import os
import zipfile
from pathlib import Path

import pytest
from made_up import DECEMBER_2023, TODAY, chapter, group, head_office, write_irs_files

from filed_in_time import check, messages, sources
from filed_in_time.answers import TEXTS
from filed_in_time.check import CheckError, Stands
from filed_in_time.cli import main
from filed_in_time.deadlines import Month
from filed_in_time.irs import Group

README = (Path(__file__).parent.parent / "README.md").read_text("utf-8")
RECENT, OLD, JUNE_2023 = Month(2025, 12), Month(2022, 12), Month(2023, 6)
MAY_2026, MAY_2027, MAY_2028 = dt.date(2026, 5, 15), dt.date(2027, 5, 17), dt.date(2028, 5, 15)
NOVEMBER_2027 = dt.date(2027, 11, 15)


@pytest.fixture(autouse=True)
def no_downloads(monkeypatch: pytest.MonkeyPatch) -> None:
    def fetch(source: sources.Source, data_dir: Path) -> None:
        raise AssertionError(f"it asked the IRS for {source.name}")

    monkeypatch.setattr(sources, "fetch", fetch)


def ask(data: Path, *given: str, today: dt.date = TODAY) -> None:
    main(["--data-dir", str(data), "check", *given, "--today", str(today)])


def look_up(data: Path, today: dt.date = TODAY) -> check.Result:
    (result,) = check.look_up(["000000001"], data, today).results
    return result


# Reading the list


@pytest.mark.parametrize(
    "written",
    [
        "00-0000012",
        "000000012",
        "00\u20110000012",
        "00\u20130000012",
        "00 0000012",
        "12 Garden Club,00-0000012,555-0100,1-5550100,2026-12345678,1234567890,37.80436412",
        "Garden Club\t00000012\t501-555-0100",  # A spreadsheet has dropped a zero in front.
        "Our clubs: 00-0000012. One more: (000000012)",
    ],
)
def test_finds_a_tax_id_however_it_is_written(tmp_path: Path, written: str) -> None:
    clubs = tmp_path / "clubs.csv"
    clubs.write_text(f"Club,EIN\n{written}\n{written}\n00-0000007\n", "utf-8")
    assert check.tax_ids([str(clubs), "00-0000008"]) == (
        ["000000012", "000000007", "000000008"],
        [],
    )


def test_says_which_lines_it_could_not_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_irs_files(tmp_path, now=[group(1)])
    clubs = tmp_path / "clubs.csv"
    clubs.write_text("Club,EIN\nA,00-0000001\nB,00-000002\nNo number\n" + "C,1\n" * 10)
    ask(tmp_path, str(clubs))
    said = capsys.readouterr().out
    assert f"tax ID like 00-1234567: line 3 of {clubs}, line 5 of {clubs}," in said
    assert f"line 13 of {clubs} and 1 more.\n" in said
    ask(tmp_path, "00-0000001")
    assert "NOT CHECKED" not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("given", "error"),
    [
        ("clubs-20261230.csv", "clubs-20261230.csv isn't a tax ID like 00-1234567, or a file"),
        ("00-000001", "there's no tax ID like 00-1234567 in 00-000001"),
    ],
)
def test_says_what_is_wrong_with_the_list(tmp_path: Path, given: str, error: str) -> None:
    with pytest.raises(SystemExit) as stopped:
        ask(tmp_path, "00-0000001", given)
    assert error in str(stopped.value)


def test_a_spreadsheet_has_to_be_saved_as_csv(tmp_path: Path) -> None:
    (tmp_path / "clubs.xlsx").write_bytes(b"PK\x03\x04\xff\x00 12345678 ")
    with pytest.raises(CheckError, match="If it's a spreadsheet, save it as CSV"):
        check.tax_ids([str(tmp_path / "clubs.xlsx")])


# How a group stands


@pytest.mark.parametrize(
    ("this", "epostcard", "today", "stands", "day"),
    [
        (group(1), DECEMBER_2023, TODAY, Stands.AT_RISK, MAY_2027),
        (group(1), DECEMBER_2023, MAY_2027, Stands.AT_RISK, MAY_2027),
        (group(1), DECEMBER_2023, dt.date(2027, 5, 18), Stands.UNCLEAR, MAY_2027),
        (group(1), DECEMBER_2023, MAY_2026, Stands.BEHIND, MAY_2027),
        (group(1, last_return=None), Month(2024, 12), TODAY, Stands.BEHIND, MAY_2028),
        (group(1, last_return=RECENT), None, TODAY, Stands.FINE, dt.date(2029, 5, 15)),
        (group(1), RECENT, TODAY, Stands.FINE, dt.date(2029, 5, 15)),  # The list is behind.
        (group(1, last_return=RECENT), OLD, TODAY, Stands.FINE, dt.date(2029, 5, 15)),
        (group(1, last_return=OLD), OLD, TODAY, Stands.UNCLEAR, MAY_2026),
        # Recognized since, but it never lost its status. Some lose it on that day anyway.
        (group(1, recognized=Month(2025, 9)), None, TODAY, Stands.AT_RISK, MAY_2027),
        (group(1, filing_code="06"), None, TODAY, Stands.NO_FORM, None),
    ],
)
def test_says_how_a_group_stands(
    tmp_path: Path,
    this: Group,
    epostcard: Month | None,
    today: dt.date,
    stands: Stands,
    day: dt.date | None,
) -> None:
    write_irs_files(tmp_path, now=[this], last_filed={1: epostcard} if epostcard else {})
    result = look_up(tmp_path, today)
    assert (result.stands, result.day) == (stands, day)


@pytest.mark.parametrize(
    ("last_return", "ends_in", "today", "stands", "day"),
    [
        # The rule says November, and its old month says May.
        (Month(2023, 12), 6, TODAY, Stands.AT_RISK, MAY_2027),
        (Month(2023, 12), 6, dt.date(2026, 7, 1), Stands.AT_RISK, MAY_2027),
        (Month(2023, 12), 6, dt.date(2027, 5, 18), Stands.AT_RISK, NOVEMBER_2027),
        # The other way round.
        (JUNE_2023, 12, dt.date(2025, 7, 1), Stands.AT_RISK, MAY_2026),
        (JUNE_2023, 12, TODAY, Stands.UNCLEAR, MAY_2026),
    ],
)
def test_names_the_earlier_day_after_a_new_tax_year(
    tmp_path: Path, last_return: Month, ends_in: int, today: dt.date, stands: Stands, day: dt.date
) -> None:
    write_irs_files(tmp_path, now=[group(1, last_return=last_return, tax_year_ends_in=ends_in)])
    result = look_up(tmp_path, today)
    assert (result.stands, result.day) == (stands, day)


@pytest.mark.parametrize(
    ("recognized", "ends_in", "today", "stands", "day"),
    [
        (Month(2026, 3), 12, TODAY, Stands.NEW, MAY_2027),
        (Month(2026, 3), 12, MAY_2027, Stands.NEW, MAY_2027),
        (Month(2026, 3), 12, dt.date(2027, 5, 18), Stands.NEW, MAY_2028),
        (Month(2025, 3), 12, TODAY, Stands.NEW, MAY_2027),
        (Month(2025, 3), 12, MAY_2027, Stands.NEW, MAY_2027),
        (Month(2025, 3), 12, dt.date(2027, 5, 18), Stands.AT_RISK, MAY_2028),
        (Month(2024, 3), 12, TODAY, Stands.AT_RISK, MAY_2027),
        (Month(2024, 3), 0, TODAY, Stands.AT_RISK, MAY_2027),
        (Month(2024, 3), 12, MAY_2027, Stands.AT_RISK, MAY_2027),
        (Month(2024, 3), 12, dt.date(2027, 5, 18), Stands.UNCLEAR, None),
        (Month(2024, 6), 6, TODAY, Stands.UNCLEAR, None),
        (Month(2024, 7), 6, TODAY, Stands.AT_RISK, NOVEMBER_2027),
        (Month(1993, 3), 12, TODAY, Stands.UNCLEAR, None),
        (None, 12, TODAY, Stands.UNCLEAR, None),
    ],
)
def test_a_group_that_never_filed_has_a_last_day_too(
    tmp_path: Path,
    recognized: Month | None,
    ends_in: int,
    today: dt.date,
    stands: Stands,
    day: dt.date | None,
) -> None:
    never = group(1, last_return=None, recognized=recognized, tax_year_ends_in=ends_in)
    write_irs_files(tmp_path, now=[never])
    result = look_up(tmp_path, today)
    assert (result.stands, result.day) == (stands, day)


@pytest.mark.parametrize(
    ("now", "stands"),
    [
        ([], Stands.LOST),
        ([group(1, last_return=OLD)], Stands.UNCLEAR),  # One of the two lists is wrong.
        ([group(1, last_return=OLD, recognized=Month(2026, 2))], Stands.UNCLEAR),
        ([group(1, last_return=Month(2026, 5))], Stands.FINE),  # It must have it back.
        ([group(1, last_return=OLD, recognized=Month(2026, 8))], Stands.NEW),
        ([group(1, last_return=None, recognized=Month(2026, 8))], Stands.NEW),
    ],
)
def test_knows_who_has_lost_the_status(tmp_path: Path, now: list[Group], stands: Stands) -> None:
    write_irs_files(tmp_path, now=now, lost=[1])
    result = look_up(tmp_path)
    assert result.stands == stands
    assert ("May 15, 2026" in result.says) is (stands in (Stands.LOST, Stands.UNCLEAR))


@pytest.mark.parametrize(
    ("last_return", "today", "stands", "day"),
    [
        (OLD, TODAY, Stands.NEW, MAY_2027),  # By its last filing, it would have lost it in May.
        (Month(2023, 12), dt.date(2027, 5, 18), Stands.NEW, MAY_2028),
        (RECENT, TODAY, Stands.FINE, dt.date(2029, 5, 15)),
        (Month(2026, 12), dt.date(2029, 6, 1), Stands.AT_RISK, dt.date(2030, 5, 15)),
    ],
)
def test_the_three_years_start_again_when_the_status_is_back(
    tmp_path: Path, last_return: Month, today: dt.date, stands: Stands, day: dt.date
) -> None:
    write_irs_files(tmp_path, now=[group(1, last_return=last_return)], lost=[1], got_it_back=[1])
    result = look_up(tmp_path, today)
    assert (result.stands, result.day) == (stands, day)


def test_the_latest_date_counts_if_it_happened_more_than_once(tmp_path: Path) -> None:
    write_irs_files(tmp_path, now=[group(1, last_return=OLD)])
    dates = ("15-MAY-2012||16-JUN-2013", "15-MAY-2026||16-JUN-2026", "15-MAY-2019||16-JUN-2020")
    with zipfile.ZipFile(sources.latest(sources.REVOCATIONS, tmp_path).path, "w") as file:
        file.writestr("list.txt", "\n".join(f"000000001{'|' * 9}{each}" for each in dates))
    assert "tax-exempt since 2026" in look_up(tmp_path).says


def test_a_group_that_says_it_has_closed_is_left_in_peace(tmp_path: Path) -> None:
    write_irs_files(tmp_path, now=[group(1)], last_filed={1: DECEMBER_2023}, closed=[1])
    assert look_up(tmp_path).stands is Stands.CLOSED


# What it says


def test_the_readme_shows_what_it_really_says(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    names = {1: "MAPLE STREET GARDEN CLUB", 2: "RIVERSIDE CHESS CLUB"}
    now = [group(1, name=names[1]), group(2, name=names[2], last_return=RECENT)]
    write_irs_files(tmp_path, now=now, last_filed={1: DECEMBER_2023, 2: RECENT}, lost=[3])
    ask(tmp_path, "00-0000002", "00-0000003", "00-0000001")
    said = capsys.readouterr().out
    assert f"```text\n{said.partition(messages.INSTRUCTIONS)[0]}HOW TO FILE" in README
    assert messages.INSTRUCTIONS in said
    assert TEXTS["lost"].text in said
    assert not (tmp_path / "filed-in-time.sqlite3").exists(), "it saves nothing"


@pytest.mark.parametrize(
    ("this", "epostcard", "line"),
    [
        (group(1), OLD, "file by May 17, 2027, last filed for 2023, on a longer form"),
        (
            group(1, last_return=Month(2024, 12)),
            Month(2024, 12),
            "last filed for 2024. Without a newer filing, the status is lost on May 15, 2028",
        ),
        (
            group(1, last_return=OLD),
            OLD,
            "the last day to file was May 15, 2026, last filed for 2022",
        ),
        (
            group(1, last_return=None, recognized=Month(2024, 3)),
            None,
            "file by May 17, 2027, tax-exempt since 2024 and nothing filed since",
        ),
        (
            group(1, last_return=None, recognized=Month(2026, 3)),
            None,
            "file by May 17, 2027, tax-exempt since 2026 and nothing filed since",
        ),
        (group(1, last_return=None), None, "tax-exempt since 2010, but nothing on file"),
        (group(2), Month(2024, 12), "last filed for 2024"),
    ],
)
def test_the_line_about_a_group(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    this: Group,
    epostcard: Month | None,
    line: str,
) -> None:
    now = [this._replace(chapter="C/O A VOLUNTEER")]
    write_irs_files(tmp_path, now=now, last_filed={1: epostcard} if epostcard else {})
    ask(tmp_path, "00-0000001")
    said = capsys.readouterr().out
    who = "  EXAMPLE GROUP 1, Oakland, CA" if this.ein == "000000001" else ""
    assert f":\n- 00-0000001{who}: {line}\n\n" in said
    assert said.startswith("1 tax ID, checked")
    assert "VOLUNTEER" not in said, "it may be a name, and only a chapter's number helps anyone"


@pytest.mark.parametrize(
    ("office", "said"),
    [
        (head_office(9, last_return=Month(2023, 8)), "file by January 15, 2027, last filed"),
        (head_office(9, last_return=Month(2022, 8)), "the last day to file was January 15, 2026"),
        (head_office(9, last_return=OLD), "on the list of lost statuses for May 15, 2026, but"),
        (head_office(9, name="CLOSED LEAGUE"), "its last e-Postcard says that it has closed"),
        (head_office(9), ""),
        (None, "LOOK UP THE HEAD OFFICE."),
    ],
)
def test_says_first_of_all_if_the_head_office_is_in_danger(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], office: Group | None, said: str
) -> None:
    not_theirs = head_office(8, "0043", name="ANOTHER LEAGUE", last_return=Month(2023, 8))
    now = [chapter(1, last_return=RECENT), not_theirs, *([office] if office else [])]
    is_lost, is_closed = "lost" in said, "closed" in said
    closed = {"last_filed": {9: RECENT}, "closed": [9]} if is_closed else {}
    write_irs_files(tmp_path, now=now, lost=[9] if is_lost else [], **closed)  # type: ignore[arg-type]
    ask(tmp_path, "00-0000001")
    first = capsys.readouterr().out.partition("NOT AT RISK:")[0]
    assert said in first
    assert "ANOTHER LEAGUE" not in first
    assert ("HEAD OFFICE" in first) is bool(said)
    assert ("FIRST OF ALL" in first) is (said != "" and office is not None)


def test_a_chapter_that_is_up_to_date_hears_nothing_about_group_returns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_irs_files(tmp_path, now=[chapter(1, last_return=RECENT), head_office(9)])
    ask(tmp_path, "00-0000001")
    said = capsys.readouterr().out
    assert "If the head office files one return" not in said
    assert messages.INSTRUCTIONS not in said


def test_a_head_office_gets_the_advice_that_fits_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    now = [head_office(9, last_return=None), chapter(1)]  # Even if it used an e-Postcard.
    write_irs_files(tmp_path, now=now, last_filed={1: DECEMBER_2023, 9: Month(2023, 8)})
    ask(tmp_path, "00-0000009")
    said = capsys.readouterr().out
    assert "all of its chapters lose theirs with it" in said
    assert messages.OFFICE_INSTRUCTIONS in said
    assert messages.INSTRUCTIONS not in said
    assert "If the head office files one return" not in said
    ask(tmp_path, "00-0000001")
    said = capsys.readouterr().out
    assert messages.OFFICE_INSTRUCTIONS in said, "its chapters depend on it"
    assert messages.INSTRUCTIONS in said
    assert "GROUP 1, No. 1, Oakland, CA: file by May 17, 2027, last filed for 2023\n" in said
    assert "If the head office files one return for all of its chapters" in said
    write_irs_files(tmp_path, now=[head_office(9, last_return=Month(2024, 12))])
    for later in (messages.OFFICE_REVIEW_DUE - dt.timedelta(days=1), messages.OFFICE_REVIEW_DUE):
        said = check.to_text(check.look_up(["000000009"], tmp_path, later), [], later)
        assert "file by May 15, 2028" in said
        is_up_to_date = later < messages.OFFICE_REVIEW_DUE
        assert (messages.OFFICE_INSTRUCTIONS in said) is is_up_to_date
        assert (messages.INSTRUCTIONS in said) is not is_up_to_date
    ask(tmp_path, "00-0000009")
    assert messages.OFFICE_INSTRUCTIONS not in capsys.readouterr().out, "it still has time"


def test_who_files_a_longer_form_gets_the_longer_advice_in_time(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    new = group(4, last_return=None, recognized=Month(2026, 3))
    now = [group(1), group(2, last_return=Month(2024, 12)), group(3, last_return=OLD), new]
    write_irs_files(tmp_path, now=now)
    ask(tmp_path, "00-0000001")
    said = capsys.readouterr().out
    assert messages.OFFICE_INSTRUCTIONS in said
    assert messages.INSTRUCTIONS not in said
    assert TEXTS["lost"].text not in said
    # The second has time, for the third it may be too late, and the fourth is new.
    for ein in ("00-0000002", "00-0000003", "00-0000004"):
        ask(tmp_path, ein)
        said = capsys.readouterr().out
        assert messages.OFFICE_INSTRUCTIONS not in said
        assert messages.INSTRUCTIONS in said
        assert (TEXTS["lost"].text in said) is (ein == "00-0000003")


def test_who_never_filed_a_longer_form_gets_the_longer_advice_too(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    never = group(1, last_return=None, recognized=Month(2024, 3), filing_code="01")
    write_irs_files(tmp_path, now=[never, never._replace(ein="000000002", filing_code="02")])
    ask(tmp_path, "00-0000001")
    said = capsys.readouterr().out
    assert "since 2024 and nothing filed since. The IRS expects a longer form\n" in said
    assert messages.OFFICE_INSTRUCTIONS in said
    ask(tmp_path, "00-0000002")
    said = capsys.readouterr().out
    assert "longer form" not in said.partition("HOW TO FILE")[0]
    assert messages.OFFICE_INSTRUCTIONS not in said


@pytest.mark.parametrize(("days", "may_be_lost"), [(1, True), (120, True), (121, False)])
def test_warns_as_long_as_a_loss_may_not_be_listed_yet(
    tmp_path: Path, days: int, may_be_lost: bool
) -> None:
    write_irs_files(tmp_path, now=[group(1, last_return=None, recognized=Month(2025, 3))])
    result = look_up(tmp_path, MAY_2027 + dt.timedelta(days=days))
    assert (result.stands, result.day) == (Stands.AT_RISK, MAY_2028)
    assert ("It may have lost its status on May 17, 2027" in result.says) is may_be_lost


def test_the_earliest_day_comes_first(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    now = [group(1), group(2, last_return=Month(2023, 9)), group(3, last_return=Month(2023, 11))]
    write_irs_files(tmp_path, now=now)
    ask(tmp_path, "00-0000001", "00-0000002", "00-0000003")
    said = capsys.readouterr().out
    assert sorted(range(1, 4), key=lambda n: said.index(f"00-000000{n}")) == [2, 3, 1]


# The files


def test_asks_for_newer_files_once_a_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    asked: list[sources.Source] = []
    monkeypatch.setattr(sources, "fetch", lambda source, data_dir: asked.append(source))
    write_irs_files(tmp_path, now=[group(1)], last_filed={1: DECEMBER_2023})
    ask(tmp_path, "00-0000001")
    assert asked == []
    long_ago = dt.datetime(2026, 12, 24, tzinfo=dt.UTC).timestamp()
    os.utime(sources.latest(sources.REVOCATIONS, tmp_path).path, (long_ago, long_ago))
    ask(tmp_path, "00-0000001")
    assert asked == [sources.REVOCATIONS]
    assert "Downloading" not in capsys.readouterr().err


def test_old_files_are_better_than_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    asked = []

    def fetch(source: sources.Source, data_dir: Path) -> None:
        asked.append(source)
        raise sources.DownloadError("no connection")

    monkeypatch.setattr(sources, "fetch", fetch)
    with pytest.raises(SystemExit, match="isn't downloaded yet"):
        ask(tmp_path, "00-0000001")
    assert "Downloading a public file from the IRS: epostcards" in capsys.readouterr().err
    assert len(asked) == 1, "without a connection, there's no point in trying the others"
    write_irs_files(tmp_path, now=[group(1)], last_filed={1: DECEMBER_2023})
    for source in check.FILES:
        os.utime(sources.latest(source, tmp_path).path, (0, 0))
    ask(tmp_path, "00-0000001")
    printed = capsys.readouterr()
    assert "Couldn't look for newer files. no connection" in printed.err
    assert "file by May 17, 2027" in printed.out
