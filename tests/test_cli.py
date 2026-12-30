"""Run the real commands on the made-up files."""

import datetime as dt
import time
import zipfile
from pathlib import Path

import pytest
from conftest import CANARY, FIXTURES
from made_up import (
    DECEMBER_2023,
    MAY,
    TODAY,
    chapter,
    epostcard,
    group,
    write_irs_files,
    write_lists,
    zipped,
)
from test_research import TARGET
from test_visit import Web

from filed_in_time import pages, report, research, sources, survey, visit, websites
from filed_in_time.cli import main
from filed_in_time.deadlines import Month
from filed_in_time.research import Target
from filed_in_time.risk import Status
from filed_in_time.sources import CachedFile, Source
from filed_in_time.store import open_store


def run(data_dir: Path, *args: str) -> None:
    main(["--data-dir", str(data_dir), *args])


def test_report(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run(data_dir, "report", "--today", "2026-12-29")
    output = capsys.readouterr().out
    assert output == (FIXTURES / "expected-report.md").read_text()


def test_the_report_goes_by_the_tax_year_a_group_has_now(tmp_path: Path) -> None:
    """By their old months, the first two would be due in March 2028, and the third in May 2027."""
    october = Month(2024, 10)
    now = [group(n, last_return=october, tax_year_ends_in=12) for n in (1, 2)]
    now += [group(3, tax_year_ends_in=11), group(4, tax_year_ends_in=6)]
    filed = {1: october, 2: october, 3: DECEMBER_2023, 4: DECEMBER_2023}
    filed[5] = october  # This one isn't on the list any more, and wouldn't be due until 2028.
    write_irs_files(tmp_path, now=now, last_filed=filed)
    found = report.build(tmp_path, TODAY, "CA")
    assert dict(found.at_risk) == {MAY: 2, dt.date(2027, 11, 15): 1}
    assert dict(found.statuses) == {Status.AT_RISK: 3}
    assert (found.stand_in, found.stand_in_matches) == (2, 0), "none of those is due in May"


def test_a_share_is_never_all_of_them_if_one_is_missing() -> None:
    parts = [(999, 1000), (1000, 1000), (1, 3), (0, 5), (0, 0)]
    assert [report._share(*part) for part in parts] == ["99%", "100%", "33%", "0%", "n/a"]


def test_the_report_names_no_one(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run(data_dir, "report", "--today", "2026-12-29")
    output = capsys.readouterr().out
    assert CANARY not in output
    for line in (FIXTURES / "active-list.csv").read_text("latin-1").splitlines()[1:]:
        ein, name = line.split(",")[:2]
        assert ein not in output
        assert name not in output


def test_report_before_fetch_says_what_to_do(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="Run: filed-in-time fetch"):
        run(tmp_path, "report")


def test_one_file_that_cannot_be_had_does_not_keep_the_others_away(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def all_but_two(source: Source, folder: Path) -> tuple[CachedFile, bool]:
        if source in (sources.REVOCATIONS, sources.BARRED_IN_CALIFORNIA):
            raise sources.DownloadError(f"{source.url}: HTTP Error 500")
        return sources.latest(source, folder), True

    monkeypatch.setattr(sources, "fetch", all_but_two)
    with pytest.raises(SystemExit) as error:
        run(data_dir, "fetch")
    assert str(error.value) == (
        "filed-in-time: couldn't download everything:\n"
        f"- {sources.REVOCATIONS.url}: HTTP Error 500\n"
        f"- {sources.BARRED_IN_CALIFORNIA.url}: HTTP Error 500"
    )
    output = capsys.readouterr().out
    assert "snapshot saved" in output
    assert "health-care-exclusions: downloaded the copy from 2026-12-16" in output


def test_fetch_always_leaves_a_snapshot(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def already_have(source: Source, folder: Path) -> tuple[CachedFile, bool]:
        return sources.latest(source, folder), False

    monkeypatch.setattr(sources, "fetch", already_have)
    run(data_dir, "fetch")
    assert (data_dir / "snapshots" / "epostcards-2026-12-24.csv.gz").exists()
    output = capsys.readouterr().out
    assert "snapshot saved" in output
    assert "federal-sanctions: already have the copy from 2026-12-16" in output

    run(data_dir, "fetch")
    assert "snapshot saved" not in capsys.readouterr().out


DATES = ("--today", "2026-12-29", "--due", "2027-05-17")


@pytest.fixture
def with_websites(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Groups 1 to 4 are at risk. The first two and the chapter gave a website."""
    now = [group(1), group(2, state="NV"), group(3), chapter(4), group(5)]
    write_irs_files(tmp_path, now=now)
    sites = {1: "one.example", 2: "two.example", 4: "four.example", 5: "five.example"}
    rows = [epostcard(f"{n:09d}", DECEMBER_2023, field_8=sites.get(n, "N/A")) for n in range(1, 6)]
    zipped(sources.latest(sources.EPOSTCARDS, tmp_path).path, "\n".join(rows))
    web = Web(
        {
            "https://one.example": "<h1>Example Group 1</h1>May 2, 2026<p>info@one.example",
            "https://five.example": "For sale",
            "https://www.irs.gov/robots.txt": "",  # So it knows that it's online.
        }
    )
    monkeypatch.setattr(pages, "open_once", lambda url, timeout=0: web(url))
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    return tmp_path


def test_reads_the_websites_of_single_groups_once(
    with_websites: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(with_websites, "websites", *DATES, "--limit", "2")
    assert "3 of 4 single groups gave a site of their own.\nReading 2." in capsys.readouterr().out
    run(with_websites, "websites", *DATES)
    output = capsys.readouterr().out
    assert "Reading 1." in output
    assert "# Contacts on the websites of 3 groups" in output
    assert "| **A contact to check** | 1 | 33% |" in output
    run(with_websites, "websites", "--totals")
    assert capsys.readouterr().out == output[output.index("# Contacts") :]
    with open_store(with_websites) as store:
        assert [finding.target.ein for finding in store.findings()] == ["000000001"]
        assert store.sites().keys() == {"000000001", "000000002", "000000005"}


def test_goes_through_the_sites_in_one_random_order(with_websites: Path) -> None:
    """However often it's stopped, the contacts found first are a random part of them all."""
    places = {
        ein: research.place(TARGET._replace(ein=ein), seed=2)
        for ein in ("000000001", "000000002", "000000005")
    }
    in_order = sorted(places, key=lambda ein: places[ein])
    assert in_order != sorted(places), "or this test would show nothing"
    for count in (1, 2, 3):
        run(with_websites, "websites", *DATES, "--limit", "1", "--seed", "2")
        with open_store(with_websites) as store:
            assert store.sites().keys() == set(in_order[:count])


def test_reads_no_site_of_a_group_that_is_left_out(
    with_websites: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_lists(with_websites, barred={1: "Revoked"}, published="2027-01-06")
    run(with_websites, "websites", *DATES)
    assert "1 of 4 groups are left out, because they" in capsys.readouterr().out
    with open_store(with_websites) as store:
        assert store.sites().keys() == {"000000002", "000000005"}


def test_stopping_is_no_accident(
    with_websites: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def stop(*args: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(websites, "run", stop)
    run(with_websites, "websites", *DATES)
    assert "Stopped. Run the same command again to go on." in capsys.readouterr().out


@pytest.fixture
def asked(with_websites: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The EIN of each group that Claude would have been asked about."""
    eins: list[str] = []

    def note(client: object, store: object, targets: list[Target], *rest: object) -> None:
        eins.extend(target.ein for target in targets)

    monkeypatch.setattr("filed_in_time.cli._claude", lambda: open_store(with_websites))
    monkeypatch.setattr(survey, "run", note)
    return eins


def test_leaves_claudes_groups_to_claude(with_websites: Path, asked: list[str]) -> None:
    """They were drawn at random, and have to stay a fair sample."""
    run(with_websites, "research", *DATES)
    assert sorted(asked) == ["000000001", "000000003", "000000004", "000000005"]
    run(with_websites, "websites", *DATES)
    with open_store(with_websites) as store:
        assert store.sites().keys() == {"000000002"}, "the only one in another state"


def test_never_pays_for_a_group_that_is_left_out(with_websites: Path, asked: list[str]) -> None:
    run(with_websites, "research", *DATES, "--sample", "3")
    drawn = set(asked)
    asked.clear()
    everyone = {1, 3, 4, 5}
    write_lists(with_websites, dict.fromkeys(everyone, "Suspended"), published="2027-01-06")
    run(with_websites, "research", *DATES, "--sample", "100")
    assert asked == []
    with open_store(with_websites) as store:
        assert {target.ein for target in store.sample()} == drawn, "and no more are drawn"


def test_a_group_with_a_contact_can_still_be_drawn(with_websites: Path, asked: list[str]) -> None:
    """Otherwise the sample wouldn't be random. survey.py skips it, so nobody pays for it."""
    run(with_websites, "websites", *DATES)
    run(with_websites, "research", *DATES)
    assert sorted(asked) == ["000000001", "000000003", "000000004", "000000005"]


def test_reads_no_site_that_another_group_gave_too(with_websites: Path) -> None:
    """The other one isn't even at risk, so only the whole file can tell."""
    path = sources.latest(sources.EPOSTCARDS, with_websites).path
    with zipfile.ZipFile(path) as archive:
        rows = archive.read("data.txt").decode("latin-1")
    neighbor = epostcard("000000099", Month(2026, 12), field_8="WWW.ONE.EXAMPLE/")
    zipped(path, f"{rows}\n{neighbor}")
    run(with_websites, "websites", *DATES)
    with open_store(with_websites) as store:
        assert store.sites().keys() == {"000000002", "000000005"}


def test_can_try_the_sites_again_that_did_not_open(
    with_websites: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(with_websites, "websites", *DATES)
    with open_store(with_websites) as store:
        assert store.sites()["000000002"] == "the site doesn't open"
    capsys.readouterr()
    run(with_websites, "websites", *DATES)
    assert "Reading" not in capsys.readouterr().out
    run(with_websites, "websites", *DATES, "--again", "--limit", "1")
    output = capsys.readouterr().out
    assert "Reading 1." in output
    assert "# Contacts on the websites of 3 groups" in output, "the others still count"


@pytest.mark.parametrize(
    ("how", "is_tried"),
    [
        (visit.NOT_OPEN, True),
        (visit.HALF_OPEN, True),
        (visit.TOO_BUSY, True),
        (websites.UNREADABLE, True),
        (visit.TURNED_AWAY, False),
        ("the site doesn't show the group's name", False),
    ],
)
def test_tries_again_only_where_the_answer_may_not_last(
    with_websites: Path, how: str, is_tried: bool
) -> None:
    """A site that turned us away has answered."""
    with open_store(with_websites) as store:
        store.save_site(TARGET._replace(ein="000000001"), 0, how)
    run(with_websites, "websites", *DATES, "--again")
    with open_store(with_websites) as store:
        assert (store.sites()["000000001"] == websites.CONTACT) is is_tried


def test_says_so_when_this_computer_is_offline(
    with_websites: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def nothing(url: str, timeout: float = 0) -> pages.Download:
        raise pages.PageError("no network")

    monkeypatch.setattr(pages, "open_once", nothing)
    with pytest.raises(SystemExit, match="seems to be offline"):
        run(with_websites, "websites", *DATES)
    with open_store(with_websites) as store:
        assert not store.sites()
