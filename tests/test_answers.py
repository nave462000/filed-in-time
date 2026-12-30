from __future__ import annotations

import hashlib
import re

import pytest
from test_messages import AS_OF, SENDER, write, write_to_office

from filed_in_time import answers, messages

FIRST = write()


def test_the_answers_are_the_ones_that_were_reviewed() -> None:
    """If this fails, read the new wording against irs.gov before updating REVIEWED."""
    assert hashlib.sha256(answers._FILE.encode()).hexdigest() == answers.REVIEWED


@pytest.mark.parametrize("key", answers.TEXTS)
def test_an_answer_made_of_any_text_passes_every_check(key: str) -> None:
    message = answers.write(FIRST, [key], False, SENDER, AS_OF)
    assert messages.problems(message, AS_OF) == []
    assert answers.TEXTS[key].text in message.body


@pytest.mark.parametrize("key", answers.TEXTS)
def test_a_text_that_mentions_the_irs_says_which_page_backs_it(key: str) -> None:
    text = answers.TEXTS[key]
    pages = [*text.checked_against, *re.findall(r"https://[^\s)]+", text.text)]
    assert all(page.startswith("https://www.irs.gov/") for page in pages)
    if key != "who":
        assert text.checked_against


def test_puts_the_filing_steps_last_whatever_order_they_were_picked_in() -> None:
    body = answers.write(FIRST, ["how", "cost", "real"], False, SENDER, AS_OF).body
    places = [body.index(answers.TEXTS[key].text) for key in ("real", "cost", "how")]
    assert places == sorted(places)
    assert places[-1] < body.index("WHO WE ARE")


def test_a_head_office_that_asks_how_to_file_gets_its_own_steps() -> None:
    message = answers.write(write_to_office(), ["how"], False, SENDER, AS_OF)
    assert messages.OFFICE_INSTRUCTIONS in message.body
    assert messages.INSTRUCTIONS not in message.body
    assert messages.problems(message, AS_OF) == []


@pytest.mark.parametrize("key", answers.TEXTS)
def test_a_head_office_is_never_told_what_to_do_with_an_e_postcard(key: str) -> None:
    message = answers.write(write_to_office(), [key], False, SENDER, AS_OF)
    fits = key not in answers.NOT_FOR_OFFICES
    assert (answers.GAP in message.body) is not fits
    assert (answers.TEXTS[key].text in message.body) is (fits and key != "how")
    if key != "how":  # That one has its own version.
        said = message.body.replace(messages.OFFICE_INSTRUCTIONS, "")
        assert not re.search(r"990-?n\b", said, re.IGNORECASE)


def test_answers_in_the_same_thread() -> None:
    message = answers.write(FIRST, ["cost"], False, SENDER, AS_OF)
    assert message.subject == f"Re: {FIRST.subject}"
    assert answers.write(message, ["cost"], False, SENDER, AS_OF).subject == message.subject


def test_a_question_no_text_covers_leaves_a_gap_only_a_person_can_fill() -> None:
    message = answers.write(FIRST, ["cost"], True, SENDER, AS_OF)
    assert any("blank to fill in" in problem for problem in messages.problems(message, AS_OF))
    filled = message._replace(body=message.body.replace(answers.GAP, "Yes, that's us."))
    assert messages.problems(filled, AS_OF) == []
