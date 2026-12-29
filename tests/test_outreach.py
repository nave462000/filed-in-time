"""From a research file to stored drafts, through the real commands."""

import datetime as dt
from pathlib import Path

import pytest
from made_up import chapter, write_irs_files

from filed_in_time import outreach
from filed_in_time.cli import main
from filed_in_time.deadlines import Month
from filed_in_time.store import Evidence, open_store

NOTES = """
[[parent]]
group_number = "0042"
name = "Chess League"
chapters = "clubs"
who_files = "chapters"
recipient = "Membership desk"
channel = "email"
address = "clubs@chess.example"

  [[parent.evidence]]
  claim = "Each club files for itself"
  url = "https://chess.example/tax"
  checked = 2026-12-29
"""
SENDER = 'name = "Pat Example"\npostal_address = "1 Example Street, Springfield"\n'


@pytest.fixture
def data(tmp_path: Path) -> Path:
    chess, kites = chapter(1, "0042"), chapter(2, "0043")
    files = {1: Month(2023, 12), 2: Month(2023, 12)}
    write_irs_files(tmp_path, now=[chess, kites], last_filed=files)
    (tmp_path / "parents.toml").write_text(NOTES)
    return tmp_path


def run(data: Path, *args: str) -> None:
    main(["--data-dir", str(data), *args])


def test_drafts_one_email_listing_that_parents_own_chapters(data: Path) -> None:
    run(data, "parents", "--draft", "--today", "2026-12-29")
    with open_store(data) as store:
        (draft,) = store.drafts()
    assert draft.key == "parent:0042"
    assert draft.address == "clubs@chess.example"
    assert draft.evidence == (
        Evidence("Each club files for itself", "https://chess.example/tax", dt.date(2026, 12, 29)),
    )
    assert "00-0000001" in draft.message.body
    assert "00-0000002" not in draft.message.body, "another parent's chapter"


def test_drafting_again_replaces_the_old_draft(data: Path) -> None:
    run(data, "parents", "--draft", "--today", "2026-12-29")
    (data / "parents.toml").write_text(NOTES.replace("clubs@", "help@"))
    run(data, "parents", "--draft", "--today", "2026-12-29")
    with open_store(data) as store:
        assert [draft.address for draft in store.drafts()] == ["help@chess.example"]


def test_reading_drafts_shows_what_blocks_them(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(data, "parents", "--draft", "--today", "2026-12-29")
    run(data, "drafts")
    output = capsys.readouterr().out
    assert "Evidence: Each club files for itself" in output
    assert "Not ready: It still has a blank to fill in: [sender's name]" in output

    (data / "sender.toml").write_text(SENDER)
    run(data, "parents", "--draft", "--today", "2026-12-29")
    run(data, "drafts")
    output = capsys.readouterr().out
    assert "Pat Example" in output
    assert "Not ready" not in output


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ('who_files = "chapters"', 'who_files = "nobody"', "who_files must be one of"),
        ('address = "clubs@chess.example"', "", "address"),
        (NOTES[NOTES.index("  [[parent.evidence]]") :], "", "every parent needs evidence"),
    ],
)
def test_an_incomplete_research_file_says_what_is_missing(
    data: Path, old: str, new: str, reason: str
) -> None:
    (data / "parents.toml").write_text(NOTES.replace(old, new))
    with pytest.raises(SystemExit, match=reason):
        run(data, "parents", "--draft")


def test_no_research_file_at_all(data: Path) -> None:
    (data / "parents.toml").unlink()
    with pytest.raises(outreach.NotesError, match=r"parents\.md"):
        outreach.load_notes(data)


def test_parents_prints_names_only_when_asked_to(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(data, "parents", "--today", "2026-12-29")
    assert "EXAMPLE GROUP 1" in capsys.readouterr().out
    run(data, "parents", "--today", "2026-12-29", "--totals")
    assert "EXAMPLE GROUP" not in capsys.readouterr().out


def test_drawing_a_sample_costs_nothing_and_is_kept(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for _ in range(2):
        run(data, "research", "--today", "2026-12-29", "--sample", "1", "--limit", "0")
    assert capsys.readouterr().out == "Drew 1 of 2 groups, with seed 2027.\n"
    with open_store(data) as store:
        assert len(store.sample()) == 1
        assert store.spent() == 0
