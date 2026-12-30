from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import anthropic
import httpx2
import pytest
from fake_claude import ANSWER, NOT_FOUND, FakeClaude, final, message
from made_up import TODAY
from test_research import TARGET

from filed_in_time import pages, survey
from filed_in_time.pages import PageCheck
from filed_in_time.store import Finding, HandCheck, Store, open_store

TARGETS = [TARGET._replace(ein=f"{n:09d}", name=f"CLUB NUMBER {n}") for n in range(1, 11)]


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Store]:
    monkeypatch.setattr(pages, "read_page", lambda url: "Same town on the page")
    with open_store(tmp_path) as opened:
        opened.save_sample(TARGETS)
        yield opened


def run(store: Store, claude: FakeClaude, budget: float = 40, count: int = 10) -> list[str]:
    said: list[str] = []
    survey.run(claude.client, store, TARGETS[:count], TODAY, budget, workers=1, say=said.append)
    return said


def test_saves_each_answer_with_what_the_pages_really_say(store: Store) -> None:
    run(store, FakeClaude(final(ANSWER), final(NOT_FOUND)), count=2)
    found, missing = store.findings()
    assert found.answer == ANSWER
    assert found.page_checks["claims"] == [PageCheck.FOUND, PageCheck.MISSING, PageCheck.MISSING]
    assert found.page_checks["contact"] == PageCheck.MISSING
    assert missing.answer["contact"] is None
    assert store.spent() == pytest.approx(0.06)


def test_a_contact_form_only_has_to_open(store: Store) -> None:
    form = {**ANSWER["contact"], "kind": "web form", "value": "https://garden.example/contact"}
    run(store, FakeClaude(final({**ANSWER, "contact": form})), count=1)
    assert store.findings()[0].page_checks["contact"] == PageCheck.OPENS
    assert "| Usable contacts | 1 | 0 | 0 |" in survey.totals_to_markdown(store)


def test_a_contact_form_that_does_not_open_is_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(url: str) -> str:
        raise pages.PageError("404")

    monkeypatch.setattr(pages, "read_page", broken)
    form = {**ANSWER["contact"], "kind": "web form", "value": "https://garden.example/contact"}
    assert survey.check_pages({**ANSWER, "contact": form})["contact"] == PageCheck.UNREADABLE


def test_stops_before_the_budget_not_after_it(store: Store) -> None:
    claude = FakeClaude(*[final(NOT_FOUND)] * 10)
    said = run(store, claude, budget=1.08)
    assert len(claude.requests) == 3, "a fourth call could have passed $1.08"
    assert "Stopped at the budget with 7 groups still to research." in said
    assert store.spent() <= 1.08


def test_earlier_spending_counts(store: Store) -> None:
    run(store, FakeClaude(final(NOT_FOUND)), count=1)
    claude = FakeClaude(final(NOT_FOUND))
    run(store, claude, budget=1.02)
    assert not claude.requests


def test_refuses_a_budget_the_owner_has_not_agreed_to(store: Store) -> None:
    claude = FakeClaude(final(ANSWER))
    with pytest.raises(survey.BudgetError, match="owner"):
        run(store, claude, budget=50.01)
    assert not claude.requests


def test_does_not_pay_twice_for_the_same_group(store: Store) -> None:
    run(store, FakeClaude(final(ANSWER)), count=1)
    claude = FakeClaude(final(NOT_FOUND))
    run(store, claude, count=2)
    assert len(claude.requests) == 1


def test_does_not_pay_for_a_contact_that_the_groups_website_gave_for_free(store: Store) -> None:
    store.save_site(TARGETS[0], 1, "a contact to check", ANSWER, {"claims": [], "contact": ""})
    other = TARGET._replace(ein="000000099")
    store.save_site(other, 2, "a contact to check", ANSWER, {"claims": [], "contact": ""})
    claude = FakeClaude(final(NOT_FOUND))
    run(store, claude, count=2)
    assert len(claude.requests) == 1
    totals = survey.totals_to_markdown(store)
    assert "# Contact research on 1 random groups" in totals
    assert "asked about 1 of the groups that were drawn" in totals, "the other wasn't drawn"


def test_a_call_without_an_answer_is_paid_for_and_tried_again_next_time(store: Store) -> None:
    run(store, FakeClaude(message("refusal", "")), count=1)
    assert store.spent() == pytest.approx(0.03)
    assert store.findings() == []
    run(store, FakeClaude(final(ANSWER)), count=1)
    assert len(store.findings()) == 1


REQUEST = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


@pytest.mark.parametrize(
    ("error", "assumed_cost"),
    [
        (anthropic.APIConnectionError(request=REQUEST), survey.RESERVE),
        (
            anthropic.AuthenticationError(
                "bad key", response=httpx2.Response(401, request=REQUEST), body=None
            ),
            0,
        ),
    ],
)
def test_an_error_stops_the_run_and_assumes_the_worst_about_its_cost(
    store: Store, error: Exception, assumed_cost: float
) -> None:
    claude = FakeClaude(final(ANSWER), error, final(ANSWER))
    with pytest.raises(type(error)):
        run(store, claude)
    assert len(claude.requests) == 2
    assert len(store.findings()) == 1, "the answer before it is kept"
    assert store.spent() == pytest.approx(0.03 + assumed_cost)


@pytest.mark.parametrize(
    ("changes", "usable"),
    [
        ({}, True),
        ({"contact": {**ANSWER["contact"], "confidence": "medium"}}, True),
        ({"contact": {**ANSWER["contact"], "confidence": "low"}}, False),
        ({"contact": None}, False),
        ({"same_group": "unsure"}, False),
        ({"activity": "unknown"}, False),
        ({"activity": "closed"}, False),
    ],
)
def test_usable_means_this_group_still_active_and_not_a_long_shot(
    changes: dict[str, object], usable: bool
) -> None:
    assert survey.is_usable({**ANSWER, **changes}) is usable


def test_totals_count_results_and_name_no_one(store: Store) -> None:
    doubtful = {**ANSWER, "same_group": "unsure"}
    closed = {**NOT_FOUND, "same_group": "yes", "activity": "closed"}
    run(store, FakeClaude(*map(final, (ANSWER, doubtful, closed, NOT_FOUND))), count=4)
    store.save_hand_check("000000001", HandCheck("yes", "yes", "", TODAY))
    store.save_hand_check("000000002", HandCheck("no", "no", "another town", TODAY))
    totals = survey.totals_to_markdown(store)
    assert "| **A usable contact** | 1 | 25% |" in totals
    assert "| - by email | 1 | 25% |" in totals
    assert "| A contact, but doubtful | 1 | 25% |" in totals
    assert "| - the group has closed | 1 | 25% |" in totals
    assert "- Wrong group: 1\n- Contacts with high confidence that hold up: 1 of 2\n\n" in totals
    assert "$0.12 for 4 groups: $0.03 each" in totals
    assert "CLUB NUMBER" not in totals
    assert "garden.example" not in totals


def test_the_success_rate_is_given_for_each_level_of_confidence() -> None:
    """The clearest contacts are checked first, so one number for all would look too good."""
    checks = [
        ("high", HandCheck("yes", "yes", "", TODAY)),
        ("high", HandCheck("yes", "yes", "", TODAY, left_out=True)),
        ("high", HandCheck("no", "yes", "it reaches somebody else", TODAY)),
        ("high", HandCheck("yes", "unsure", "", TODAY)),
        ("medium", HandCheck("yes", "yes", "", TODAY)),
        ("medium", HandCheck("yes", "no", "", TODAY)),
        ("medium", HandCheck("unsure", "yes", "", TODAY)),
        ("medium", None),
    ]
    findings = [
        Finding(
            TARGET,
            {**ANSWER, "contact": {**ANSWER["contact"], "confidence": level}},
            {},
            check,
            TODAY,
        )
        for level, check in checks
    ]
    lines = survey.hand_checked(findings)
    assert "- Wrong group: 1" in lines
    assert [line for line in lines if "hold up" in line] == [
        "- Contacts with high confidence that hold up: 2 of 4",
        "- Contacts with medium confidence that hold up: 1 of 3",
    ]


def test_new_research_discards_the_old_hand_check(store: Store) -> None:
    run(store, FakeClaude(final(ANSWER)), count=1)
    store.save_hand_check("000000001", HandCheck("yes", "yes", "", TODAY))
    store.save_finding(TARGETS[0], NOT_FOUND, {"claims": [], "contact": None})
    assert store.findings()[0].hand_check is None


def test_counts_only_what_claude_found(store: Store) -> None:
    """What the free website reader found has totals of its own."""
    run(store, FakeClaude(final(ANSWER)), count=1)
    other = TARGET._replace(ein="000000099")
    store.save_site(other, 1, "a contact to check", ANSWER, store.findings()[0].page_checks)
    assert len(store.findings()) == 2
    assert "# Contact research on 1 random groups" in survey.totals_to_markdown(store)
