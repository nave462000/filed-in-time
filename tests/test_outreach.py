"""From a research file to stored drafts, through the real commands."""

import datetime as dt
from pathlib import Path

import pytest
from fake_claude import ANSWER, NOT_FOUND, claim
from made_up import TODAY, chapter, write_irs_files, write_lists
from test_research import TARGET

from filed_in_time import outreach
from filed_in_time.cli import main
from filed_in_time.deadlines import Month
from filed_in_time.messages import Message, Sender
from filed_in_time.pages import PageCheck
from filed_in_time.risk import Status
from filed_in_time.store import (
    Draft,
    Evidence,
    Finding,
    HandCheck,
    Sent,
    Standing,
    Subject,
    open_store,
)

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
    assert draft.subjects == (Subject("000000001", Month(2023, 12), dt.date(2027, 5, 17)),)


def test_an_email_names_the_earlier_day_and_the_totals_go_by_the_rule(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """This chapter has changed its tax year. The rule says November, and its old month says May."""
    now = [chapter(1, "0042"), chapter(3, "0042", tax_year_ends_in=6)]
    write_irs_files(data, now=now, last_filed={1: Month(2023, 12), 3: Month(2023, 12)})
    run(data, "parents", "--draft", "--today", "2026-12-29")
    with open_store(data) as store:
        (draft,) = store.drafts()
    assert "EIN 00-0000003: last filed for 2023, due May 17, 2027" in draft.message.body
    capsys.readouterr()
    run(data, "parents", "--totals", "--today", "2026-12-29")
    assert "| All | 1 | 1 | 0 |" in capsys.readouterr().out


def test_names_no_chapter_that_an_authority_has_acted_against(data: Path) -> None:
    """The head office can't be asked to help one that has been barred."""
    chapters = [chapter(1, "0042"), chapter(3, "0042"), chapter(2, "0043")]
    files = {n: Month(2023, 12) for n in (1, 2, 3)}
    write_irs_files(data, now=chapters, last_filed=files, barred={3: "Revoked"})
    run(data, "parents", "--draft", "--today", "2026-12-29")
    with open_store(data) as store:
        (draft,) = store.drafts()
        assert [subject.ein for subject in draft.subjects] == ["000000001"]
    assert "00-0000003" not in draft.message.body
    assert draft.message.subject.startswith("1 Chess League")

    write_lists(data, {1: "Revoked", 3: "Revoked"}, published="2026-12-28")
    run(data, "parents", "--draft", "--today", "2026-12-29")
    with open_store(data) as store:
        assert store.drafts() == [draft], "with nobody left to name, there's nothing to write"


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


def test_starts_over_on_an_edited_draft_only_when_told_to(data: Path) -> None:
    run(data, "parents", "--draft", "--today", "2026-12-29")
    with open_store(data) as store:
        store.edit("parent:0042", "clubs@chess.example", Message("Mine", "My own words"))
    run(data, "parents", "--draft", "--replace", "--today", "2026-12-29")
    with open_store(data) as store:
        assert store.drafts()[0].message.subject.startswith("1 Chess League club could")


@pytest.mark.usefixtures("clock")
def test_reminds_only_a_parent_that_has_not_answered(data: Path) -> None:
    run(data, "parents", "--draft", "--today", "2026-12-29")
    run(data, "parents", "--remind", "--today", "2027-03-01")
    with open_store(data) as store:
        (first,) = store.drafts()
        store.start_send(first, "<1@x>")
        store.finish_send("<1@x>", "sent")
    run(data, "parents", "--remind", "--today", "2027-02-01")
    with open_store(data) as store:
        first, reminder = store.drafts()
    assert reminder.key == "parent:0042:reminder"
    assert "We wrote to you about this on January 5, 2027." in reminder.message.body


@pytest.mark.usefixtures("clock")
def test_a_reminder_goes_to_the_address_the_owner_corrected(data: Path) -> None:
    run(data, "parents", "--draft", "--today", "2027-01-05")
    with open_store(data) as store:
        store.edit("parent:0042", "tax@chess.example", store.drafts()[0].message)
        store.start_send(store.drafts()[0], "<1@x>")
        store.finish_send("<1@x>", "sent")
    run(data, "parents", "--remind", "--today", "2027-02-01")
    with open_store(data) as store:
        assert [draft.address for draft in store.drafts()] == ["tax@chess.example"] * 2


def test_a_parent_gets_no_second_message_as_a_single_group() -> None:
    parent = {TARGET.ein: STILL[TARGET.ein]._replace(is_parent=True)}
    assert outreach.draft_groups([FOUND], PAT, parent, ()) == []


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


def test_a_bigger_sample_adds_to_the_one_already_drawn(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_irs_files(
        data,
        now=[chapter(number) for number in range(1, 21)],
        last_filed=dict.fromkeys(range(1, 21), Month(2023, 12)),
    )

    def sample(size: int) -> list[str]:
        run(data, "research", "--today", "2026-12-29", "--sample", str(size), "--limit", "0")
        with open_store(data) as store:
            return [target.ein for target in store.sample()]

    first = sample(5)
    assert len(first) == 5
    more = sample(12)
    assert more[:5] == first, "in the order they were drawn"
    assert len(set(more)) == 12
    assert "Drew 7 of 15 groups" in capsys.readouterr().out
    assert sample(5) == more, "and asking for fewer changes nothing"


FOUND = Finding(
    TARGET,
    ANSWER,
    {"claims": [PageCheck.FOUND] * 3, "contact": PageCheck.MISSING},
    hand_check=HandCheck("yes", "yes", "", TODAY),
    found_on=TODAY,
)
PAT = Sender("Pat Example", "1 Example Street, Springfield")
JANUARY = dt.date(2027, 1, 11)
STILL = {TARGET.ein: Standing(Status.AT_RISK, TARGET.last_filed, JANUARY)}


SENT = Sent(
    draft_key="group:000000001",
    organization="group:000000001",
    address="corrected@garden.example",
    message_id="<1@x>",
    method="email",
    state="sent",
    note="",
    started_at=dt.datetime(2027, 2, 3, 20, tzinfo=dt.UTC),
    day=dt.date(2027, 2, 3),
)


def draft_group(finding: Finding) -> Draft:
    (draft,) = outreach.draft_groups([finding], PAT, STILL, ())
    return draft


@pytest.mark.parametrize(
    ("quote", "address", "shown"),
    [
        (PageCheck.FOUND, PageCheck.FOUND, PageCheck.FOUND),
        (PageCheck.FOUND, PageCheck.MISSING, PageCheck.MISSING),
        (PageCheck.FOUND, PageCheck.OPENS, PageCheck.OPENS),  # A web form has no address to find.
        (PageCheck.MISSING, PageCheck.FOUND, PageCheck.MISSING),
        (PageCheck.MISSING, PageCheck.OPENS, PageCheck.MISSING),
        (PageCheck.UNREADABLE, PageCheck.UNREADABLE, PageCheck.UNREADABLE),
        ("", PageCheck.FOUND, ""),
        (PageCheck.FOUND, "", ""),
    ],
)
def test_never_shows_a_quote_as_found_only_because_the_address_was(
    quote: str, address: str, shown: str
) -> None:
    checks = {"claims": [PageCheck.FOUND, PageCheck.FOUND, quote], "contact": address}
    draft = draft_group(FOUND._replace(page_checks=checks))
    assert [item.page_check for item in draft.evidence] == ["found on the page"] * 2 + [shown]


def test_drafts_a_message_to_a_group_with_the_evidence_behind_it() -> None:
    draft = draft_group(FOUND)
    assert draft.key == "group:000000001"
    assert (draft.channel, draft.address) == ("email", "hello@garden.example")
    assert draft.message.subject == (
        "Example Garden Club could lose its tax-exempt status on May 17, 2027"
    )
    assert "Example Garden Club (EIN 00-0000001, Oakland, CA)" in draft.message.body
    assert "as of January 11, 2027" in draft.message.body, "the newest files, not the first"
    assert draft.subjects == (Subject(TARGET.ein, TARGET.last_filed, TARGET.due),)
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
    assert outreach.draft_groups([finding], PAT, STILL, ()) == []


@pytest.mark.parametrize(
    "check",
    [
        None,
        HandCheck("unsure", "yes", "", TODAY),
        HandCheck("yes", "no", "", TODAY),
        HandCheck("yes", "yes", "", TODAY, left_out=True),
    ],
)
def test_no_message_until_a_person_has_confirmed_the_contact(check: HandCheck | None) -> None:
    assert outreach.draft_groups([FOUND._replace(hand_check=check)], PAT, STILL, ()) == []


@pytest.mark.parametrize(
    "standings",
    [
        {},
        {TARGET.ein: STILL[TARGET.ein]._replace(status=Status.FILED_SINCE)},
        {TARGET.ein: STILL[TARGET.ein]._replace(last_filed=Month(2026, 12))},
    ],
)
def test_no_message_to_a_group_that_has_filed(standings: dict[str, Standing]) -> None:
    assert outreach.draft_groups([FOUND], PAT, standings, ()) == []


def test_no_message_to_a_group_that_is_left_out() -> None:
    assert outreach.draft_groups([FOUND], PAT, STILL, {"group:000000001": "of an order"}) == []
    assert outreach.draft_groups([FOUND], PAT, STILL, {"group:000000002": "of an order"})


def test_a_reminder_says_when_we_first_wrote_and_goes_only_to_those_due_one() -> None:
    assert outreach.draft_groups([FOUND], PAT, STILL, (), {}) == []
    first_sent = {"group:000000001": SENT}
    (draft,) = outreach.draft_groups([FOUND], PAT, STILL, (), first_sent)
    assert draft.key == "group:000000001:reminder"
    assert draft.address == "corrected@garden.example", "where the first message really went"
    assert draft.message.subject.startswith("Reminder: Example Garden Club could lose")
    assert "We wrote to you about this on February 3, 2027. This is the only reminder" in (
        draft.message.body
    )
    assert draft.problems() == []


def test_uses_the_irs_name_when_the_groups_own_spelling_is_unknown() -> None:
    target = TARGET._replace(name="FRIENDS OF THE OAKLAND PTA")
    draft = draft_group(FOUND._replace(target=target, answer={**ANSWER, "name": None}))
    assert draft.organization == "Friends of the Oakland PTA"


@pytest.mark.parametrize(
    ("source", "named"),
    [
        ("https://www.garden.example/about", "on garden.example"),
        ("https://[garden", "on its website"),  # It makes no sense, and must not stop the others.
    ],
)
def test_says_where_we_found_the_address(source: str, named: str) -> None:
    contact = {**ANSWER["contact"], "evidence": claim("Contact", source)}
    draft = draft_group(FOUND._replace(answer={**ANSWER, "contact": contact}))
    assert named in draft.message.body


def test_a_name_from_a_web_page_cannot_smuggle_in_a_link() -> None:
    name = "Club. Pay at https://evil.example/x"
    draft = draft_group(FOUND._replace(answer={**ANSWER, "name": name}))
    assert any("https://evil.example/x" in problem for problem in draft.problems())


def test_the_research_command_drafts_from_checked_results(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (data / "sender.toml").write_text(SENDER)
    with open_store(data) as store:
        store.save_sample([TARGET])
        store.save_finding(TARGET, ANSWER, FOUND.page_checks)
    run(data, "research", "--draft")
    assert "0 drafts saved" in (output := capsys.readouterr().out)
    assert "1 contacts have no draft until you check them" in output
    with open_store(data) as store:
        assert store.drafts() == []
        store.save_hand_check(TARGET.ein, HandCheck("yes", "yes", "", TODAY))
    run(data, "research", "--draft")
    assert "no draft until" not in capsys.readouterr().out
    with open_store(data) as store:
        assert [draft.key for draft in store.drafts()] == ["group:000000001"]
