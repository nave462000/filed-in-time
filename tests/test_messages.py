import datetime as dt
import hashlib

import pytest
from made_up import LOST, MAY, chapter, head_office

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
    for_offices = hashlib.sha256(messages.OFFICE_INSTRUCTIONS.encode()).hexdigest()
    assert for_offices == messages.OFFICE_REVIEWED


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


def write_to_office(count: int = 84, **more: object) -> Message:
    office = AtRisk(head_office(9), Month(2023, 8), dt.date(2027, 1, 15))
    about = (office, count, "Chess League", "clubs", SENDER, AS_OF)
    return messages.to_head_office(*about, **more)  # type: ignore[arg-type]


def test_a_head_office_in_danger_hears_about_itself_and_all_its_chapters() -> None:
    message = write_to_office(note="Your last return was filed in July 2024.")
    assert message.subject == (
        "You and all 84 of your clubs could lose your tax-exempt status on January 15, 2027"
    )
    said = [
        "Chess League (EIN 00-0000009) is on course to lose its federal tax-exempt status on "
        "January 15, 2027. That's what public IRS files show as of December 7, 2026.",
        "The last yearly return they have from it is for the year ending August 2023. After three "
        "missed returns in a row, the status ends automatically.",
        "With it, all 84 of your clubs would lose theirs too, even if they have filed every year. "
        "That's because they share your group exemption. The IRS explains it here: "
        "https://www.irs.gov/charities-non-profits/automatic-exemption-revocation-for-nonfiling-"
        "treatment-of-subordinates-in-group-rulings\n",
        "\n\nYour last return was filed in July 2024.\n\n",
        messages.OFFICE_INSTRUCTIONS,
    ]
    places = [message.body.index(text) for text in said]
    assert places == sorted(places)
    assert messages.INSTRUCTIONS not in message.body, "most of them can't use the e-Postcard"
    assert messages.problems(message, AS_OF) == []
    assert messages.is_about_the_office(message)
    assert not messages.is_about_the_office(SAFE)


@pytest.mark.parametrize(
    ("count", "whose"),
    [
        (1, "your club would lose its status too, even if it has filed every year"),
        (2, "both of your clubs would lose theirs too, even if they have filed every year"),
    ],
)
def test_an_email_to_a_head_office_reads_right_for_one_or_two_chapters(
    count: int, whose: str
) -> None:
    message = write_to_office(count)
    assert f"With it, {whose}." in message.body
    assert message.subject.startswith(f"You and {whose.partition(' would')[0]} could lose your")


@pytest.mark.parametrize(
    ("was_told", "opening"),
    [
        (True, "We wrote to you about this on January 4, 2027. This is the only reminder"),
        (
            False,
            "We wrote to you about some of your clubs on January 4, 2027. This is about your own "
            "organization. This is the only reminder",
        ),
    ],
)
def test_a_reminder_to_a_head_office_says_what_the_first_message_was_about(
    was_told: bool, opening: str
) -> None:
    message = write_to_office(first_sent=dt.date(2027, 1, 4), was_told=was_told)
    assert message.subject.startswith("Reminder: You and all 84")
    assert opening in message.body


def test_an_answer_may_link_the_page_about_chapters_too() -> None:
    answer = SAFE._replace(body=f"{SAFE.body}\n{messages.CHAPTERS_LOSE_IT_TOO}\n")
    assert not messages.is_about_the_office(answer)


@pytest.mark.parametrize("heading", ["WHAT STOPS IT", ""])
def test_refuses_an_email_to_a_head_office_with_other_instructions(heading: str) -> None:
    safe = write_to_office()
    assert "six more months" in safe.body
    body = safe.body.replace("six more months", "a year").replace("WHAT STOPS IT", heading)
    unsafe = safe._replace(body=body)
    assert messages.is_about_the_office(unsafe)
    assert any("word for word" in problem for problem in messages.problems(unsafe, AS_OF))


def test_the_advice_to_head_offices_is_only_good_for_one_year() -> None:
    """It names the form years that the IRS's system takes, and those change each December."""
    for day, is_too_old in ((dt.date(2027, 11, 30), False), (dt.date(2027, 12, 1), True)):
        office = AtRisk(head_office(9), Month(2024, 8), dt.date(2028, 1, 18))
        message = messages.to_head_office(office, 84, "Chess League", "clubs", SENDER, day)
        assert any("form years" in one for one in messages.problems(message, day)) is is_too_old
        family = parent(at_risk(1, dt.date(2028, 1, 18)))
        other = messages.to_parent(family, "Chess League", "clubs", "chapters", SENDER, day)
        assert messages.problems(other, day) == [], "it's only about the text for head offices"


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
