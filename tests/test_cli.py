"""Run the real commands on the made-up files."""

from pathlib import Path

import pytest
from conftest import CANARY, FIXTURES

from filed_in_time import sources
from filed_in_time.cli import main
from filed_in_time.sources import CachedFile, Source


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
