"""From a research file to stored drafts, through the real commands."""

import datetime as dt
from pathlib import Path

import pytest
from fake_claude import ANSWER, NOT_FOUND
from made_up import TODAY, chapter, write_irs_files
from test_research import TARGET

from filed_in_time import outreach
from filed_in_time.cli import main
from filed_in_time.deadlines import Month
from filed_in_time.messages import Message, Sender
from filed_in_time.pages import PageCheck
from filed_in_time.store import Evidence, Finding, open_store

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


def test_a_draft_is_not_ready_until_the_sender_is_known(data: Path) -> None:
    def problems() -> list[str]:
        run(data, "parents", "--draft", "--today", "2026-12-29")
        with open_store(data) as store:
            return store.drafts()[0].problems()

    assert any("[sender's name]" in problem for problem in problems())
    (data / "sender.toml").write_text(SENDER)
    assert problems() == []


def test_drafting_again_never_overwrites_the_owners_own_wording(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(data, "parents", "--draft", "--today", "2026-12-29")
    with open_store(data) as store:
        store.edit("parent:0042", "clubs@chess.example", Message("Mine", "My own words"))
    run(data, "parents", "--draft", "--today", "2026-12-29")
    assert "1 left alone" in capsys.readouterr().out
    with open_store(data) as store:
        assert store.drafts()[0].message.subject == "Mine"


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


FOUND = Finding(
    TARGET,
    ANSWER,
    {"claims": [PageCheck.FOUND] * 3, "contact": PageCheck.MISSING},
    hand_check=None,
    found_on=TODAY,
)
PAT = Sender("Pat Example", "1 Example Street, Springfield")


def test_drafts_a_message_to_a_group_with_the_evidence_behind_it() -> None:
    (draft,) = outreach.draft_groups([FOUND], PAT)
    assert draft.key == "group:000000001"
    assert (draft.channel, draft.address) == ("email", "hello@garden.example")
    assert draft.message.subject == (
        "Example Garden Club could lose its tax-exempt status on May 17, 2027"
    )
    assert "Example Garden Club (EIN 00-0000001, Oakland, CA)" in draft.message.body
    assert "as of December 7, 2026" in draft.message.body
    assert "We found this address on garden.example." in draft.message.body
    assert [item.claim for item in draft.evidence] == ["Same town", "Met", "Contact"]
    assert draft.evidence[-1].page_check == PageCheck.MISSING, "the address itself wasn't there"
    assert {item.checked_on for item in draft.evidence} == {TODAY}, "when the pages were opened"
    assert {item.dated for item in draft.evidence} == {"2026-10"}, "what the pages themselves say"
    assert draft.problems() == []


@pytest.mark.parametrize(
    "changes",
    [
        NOT_FOUND,
        {"same_group": "unsure"},
        {"contact": {**ANSWER["contact"], "confidence": "low"}},
        {"contact": {**ANSWER["contact"], "kind": "phone", "value": "510-555-0100"}},
    ],
)
def test_no_message_without_a_usable_written_address(changes: dict[str, object]) -> None:
    finding = FOUND._replace(answer={**ANSWER, **changes})
    assert outreach.draft_groups([finding], PAT) == []


def test_uses_the_irs_name_when_the_groups_own_spelling_is_unknown() -> None:
    target = TARGET._replace(name="FRIENDS OF THE OAKLAND PTA")
    finding = FOUND._replace(target=target, answer={**ANSWER, "name": None})
    (draft,) = outreach.draft_groups([finding], PAT)
    assert draft.organization == "Friends of the Oakland PTA"


def test_a_name_from_a_web_page_cannot_smuggle_in_a_link() -> None:
    finding = FOUND._replace(answer={**ANSWER, "name": "Club. Pay at https://evil.example/x"})
    (draft,) = outreach.draft_groups([finding], PAT)
    assert any("https://evil.example/x" in problem for problem in draft.problems())


def test_the_research_command_drafts_from_saved_results(data: Path) -> None:
    (data / "sender.toml").write_text(SENDER)
    with open_store(data) as store:
        store.save_sample([TARGET])
        store.save_finding(TARGET, ANSWER, FOUND.page_checks)
    run(data, "research", "--draft")
    with open_store(data) as store:
        assert [draft.key for draft in store.drafts()] == ["group:000000001"]
