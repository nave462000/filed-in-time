"""Run the real commands on the made-up files."""

import time
from pathlib import Path

import pytest
from conftest import CANARY, FIXTURES
from made_up import DECEMBER_2023, chapter, epostcard, group, write_irs_files, zipped
from test_visit import Web

from filed_in_time import pages, sources, survey, websites
from filed_in_time.cli import main
from filed_in_time.research import Target
from filed_in_time.sources import CachedFile, Source
from filed_in_time.store import open_store


def run(data_dir: Path, *args: str) -> None:
    main(["--data-dir", str(data_dir), *args])


def test_report(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run(data_dir, "report", "--today", "2026-12-29")
    output = capsys.readouterr().out
    assert output == (FIXTURES / "expected-report.md").read_text()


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


def test_fetch_always_leaves_a_snapshot(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def already_have(source: Source, folder: Path) -> tuple[CachedFile, bool]:
        return sources.latest(source, folder), False

    monkeypatch.setattr(sources, "fetch", already_have)
    run(data_dir, "fetch")
    assert (data_dir / "snapshots" / "epostcards-2026-12-24.csv.gz").exists()
    assert "snapshot saved" in capsys.readouterr().out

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
        }
    )
    monkeypatch.setattr(pages, "download", lambda url, timeout: web(url))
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


def test_never_pays_for_a_contact_that_was_free(with_websites: Path, asked: list[str]) -> None:
    run(with_websites, "websites", *DATES)
    run(with_websites, "research", *DATES)
    assert sorted(asked) == ["000000003", "000000004", "000000005"]
