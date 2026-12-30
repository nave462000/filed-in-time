import datetime as dt
import hashlib

import pytest
from made_up import LOST, MAY, chapter

from filed_in_time import messages
from filed_in_time.deadlines import Month
from filed_in_time.messages import Message, Sender
from filed_in_time.parents import Parent
from filed_in_time.risk import AtRisk

AS_OF = dt.date(2026, 12, 7)
SENDER = Sender("Pat Example", "1 Example Street, Springfield")


def parent(*chapters: AtRisk, **counts: int) -> Parent:
    values = {"chapters": len(chapters), "up_to_date": 0, "lost": 4} | counts
    return Parent("0042", "CHESS LEAGUE", list(chapters), **values)  # type: ignore[arg-type]


def at_risk(number: int, due: dt.date = MAY, **changes: object) -> AtRisk:
    return AtRisk(chapter(number)._replace(**changes), Month(2023, 12), due)  # type: ignore[arg-type]


def write(who_files: str = "chapters", *chapters: AtRisk, **counts: int) -> Message:
    family = parent(*(chapters or (at_risk(1), at_risk(2))), **counts)
    return messages.to_parent(family, "Chess League", "clubs", who_files, SENDER, AS_OF)


def test_the_filing_instructions_are_the_ones_a_person_reviewed() -> None:
    """If this fails, read the new wording against irs.gov before updating REVIEWED."""
    assert hashlib.sha256(messages.INSTRUCTIONS.encode()).hexdigest() == messages.REVIEWED


@pytest.mark.parametrize("who_files", messages.HOW_CHAPTERS_FILE)
def test_every_kind_of_email_passes_its_own_checks(who_files: str) -> None:
    assert messages.problems(write(who_files), AS_OF) == []


def test_an_email_says_who_when_and_as_of_which_date() -> None:
    message = write()
    assert (
        message.subject == "2 Chess League clubs could lose their tax-exempt status by May 17, 2027"
    )
    assert "on course to lose their federal tax-exempt status on May 17, 2027" in message.body
    assert "as of December 7, 2026" in message.body
    assert "Your guidance says each club files for itself" in message.body
    assert "Pat Example\n1 Example Street, Springfield" in message.body


def test_reads_right_for_a_single_chapter() -> None:
    message = write("chapters", at_risk(1))
    assert message.subject == "1 Chess League club could lose its tax-exempt status by May 17, 2027"
    assert "1 Chess League club is on course to lose its federal tax-exempt status" in message.body
    assert "The club is listed at the end" in message.body
    assert "We found this club in public IRS files" in message.body


def test_counts_each_deadline_when_there_are_several() -> None:
    february = dt.date(2027, 2, 16)
    message = write("chapters", at_risk(1, february), at_risk(2, february), at_risk(3))
    assert "status: 2 on February 16, 2027 and 1 on May 17, 2027." in message.body


def test_lists_each_chapter_soonest_first() -> None:
    sooner = at_risk(7, dt.date(2027, 2, 16), city="RENO", state="NV")
    lines = [x for x in write("chapters", at_risk(1), sooner).body.splitlines() if x[:2] == "- "]
    assert lines == [
        "- No. 7, Reno, NV, EIN 00-0000007: last filed for 2023, due February 16, 2027",
        "- No. 1, Oakland, CA, EIN 00-0000001: last filed for 2023, due May 17, 2027",
    ]


def test_leaves_out_what_may_be_a_persons_name() -> None:
    """The IRS's second name line can hold a volunteer's name after the chapter's number."""
    body = write("chapters", at_risk(1, chapter="4053 PAT VOLUNTEER")).body
    assert "No. 4053" in body
    assert "VOLUNTEER" not in body


def test_a_parent_that_files_a_group_return_gets_a_question_not_instructions() -> None:
    body = write("group return").body
    assert "so they may be fine" in body
    assert "They still list these as last filing for 2023, and" in body
    assert f"4 of your other clubs lost their status on {LOST:%B} {LOST.day}, {LOST.year}" in body
    assert "HOW TO FILE" not in body


def test_a_question_about_a_group_return_gives_every_last_year() -> None:
    """Chapters with the same deadline can have filed for different years."""
    earlier = at_risk(2)._replace(last_filed=Month(2022, 10))
    body = write("group return", at_risk(1), earlier, at_risk(3)).body
    assert "They still list these as last filing for 2022 or 2023, and" in body


def test_points_out_patterns_the_head_office_may_not_see() -> None:
    twelve = [at_risk(n, city="RENO", state="NV") for n in range(1, 13)]
    body = write("unknown", *twelve, chapters=100, up_to_date=20).body
    assert "All 12 are registered in Reno, NV" in body
    assert "Another 68 of your 100 clubs have nothing on file" in body

    body = write("unknown", *twelve, chapters=100, up_to_date=80).body
    assert "Another" not in body


SAFE = write()


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        (messages.NOT_THE_IRS, "", "isn't from the IRS"),
        (messages.NEVER_ASKS, "", "never to ask for money"),
        (messages.OPT_OUT, "", "how to opt out"),
        ("December 7, 2026", "recently", "what date"),
        ("no penalty for filing it late", "a penalty for filing late", "word for word"),
        ("https://www.irs.gov/990n", "https://irs.example/990n", "links to https://irs.example"),
        ("https://www.irs.gov/990n", "http://www.irs.gov/990n", "links to http://www.irs.gov"),
        ("Hello,", "Hello [name],", "blank to fill in: [name]"),
        ("Hello,", "Hello, please send us your password.", '"password"'),
        ("Hello,", "Hello, your donation helps.", '"donat"'),
    ],
)
def test_refuses_an_email_that_has_lost_a_safeguard(old: str, new: str, reason: str) -> None:
    assert old in SAFE.body
    unsafe = SAFE._replace(body=SAFE.body.replace(old, new))
    assert any(reason in problem for problem in messages.problems(unsafe, AS_OF))


@pytest.mark.parametrize("subject", ["Two\nlines", "Two\u2028lines", "A  gap", "Bell\x07"])
def test_a_subject_is_one_line_of_ordinary_text(subject: str) -> None:
    assert messages.problems(SAFE._replace(subject=subject), AS_OF)


@pytest.mark.parametrize("hidden", ["\x00", "\x1b", "\ud800"])
def test_a_message_has_no_hidden_characters(hidden: str) -> None:
    unsafe = SAFE._replace(body=SAFE.body + hidden)
    assert any("hidden" in problem for problem in messages.problems(unsafe, AS_OF))


def test_an_unknown_sender_blocks_the_email() -> None:
    message = messages.to_parent(
        parent(at_risk(1)), "Chess League", "clubs", "chapters", messages.UNKNOWN_SENDER, AS_OF
    )
    assert len(messages.problems(message, AS_OF)) == 2


@pytest.mark.parametrize(
    ("address", "good"),
    [
        ("clubs@chess.example", True),
        ("first.last+tag@mail.chess.example", True),
        ("a@b.example, c@d.example", False),
        ("Pat <pat@x.example>", False),
        ("pat@x.example\nBcc: other@y.example", False),
        ("a..b@x.example", False),
        (".a@x.example", False),
        ("ü@x.example", False),
        ("a@kl\u2011x.example", False),
        ("office(main)@x.example", False),
        ("mailto:a@x.example", False),
        ("a.@x.example", False),
        ("a@-x.example", False),
        ("o'brien+club@mail-1.x.example", True),
        ("nobody", False),
    ],
)
def test_knows_one_complete_address(address: str, good: bool) -> None:
    assert messages.is_email_address(address) is good
