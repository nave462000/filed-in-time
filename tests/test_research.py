from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import pytest
from fake_claude import ANSWER, FakeClaude, final, message
from made_up import DECEMBER_2023, MAY, TODAY, chapter, group, write_irs_files

from filed_in_time import claude, research
from filed_in_time.deadlines import Month
from filed_in_time.research import Target

TARGET = Target(
    ein="000000001",
    name="EXAMPLE GARDEN CLUB",
    second_name="",
    city="OAKLAND",
    state="CA",
    category="C42",
    website="https://garden.example",
    is_chapter=False,
    last_filed=Month(2023, 12),
    due=MAY,
    as_of=dt.date(2026, 12, 7),
)


def test_finds_every_group_in_the_state_with_that_deadline(tmp_path: Path) -> None:
    write_irs_files(
        tmp_path,
        now=[
            group(1, chapter="PAT MEMBER"),
            chapter(2, chapter="CHAPTER TWO"),
            group(3, state="NV"),
            group(4, last_return=Month(2024, 12)),
            group(5, last_return=Month(2023, 9)),
        ],
        last_filed=dict.fromkeys((1, 2, 3, 4), Month(2023, 12)) | {5: Month(2023, 9)},
    )
    targets = research.find_targets(tmp_path, TODAY, MAY, "CA")
    assert [target.ein for target in targets] == ["000000001", "000000002"]
    assert [target.is_chapter for target in targets] == [False, True]
    assert [target.second_name for target in targets] == ["", "CHAPTER TWO"], "no member's name"
    assert {target.due for target in targets} == {MAY}


def test_finds_them_in_every_state_unless_told_otherwise(tmp_path: Path) -> None:
    now = [group(1), group(2, state="NV")]
    write_irs_files(tmp_path, now=now, last_filed={1: DECEMBER_2023, 2: DECEMBER_2023})
    assert len(research.find_targets(tmp_path, TODAY, MAY)) == 2
    assert len(research.find_targets(tmp_path, TODAY, MAY, "NV")) == 1


def test_goes_by_the_earlier_day_if_a_group_has_changed_its_tax_year(tmp_path: Path) -> None:
    october, november = Month(2024, 10), dt.date(2027, 11, 15)
    now = [
        group(1, last_return=october, tax_year_ends_in=12),  # Its old month says March 2028.
        group(2, tax_year_ends_in=6),  # The rule says November.
        group(3, tax_year_ends_in=12),
        group(
            4, tax_year_ends_in=12, last_return=Month(2023, 8)
        ),  # Its rule's day was in May 2026.
    ]
    filed = {1: october, 2: DECEMBER_2023, 3: DECEMBER_2023, 4: Month(2023, 8)}
    write_irs_files(tmp_path, now=now, last_filed=filed)
    targets = research.find_targets(tmp_path, TODAY, MAY)
    assert [target.ein for target in targets] == ["000000001", "000000002", "000000003"]
    assert {target.due for target in targets} == {MAY}
    assert not research.find_targets(tmp_path, TODAY, november), "it's in the May batch"
    assert not research.find_targets(tmp_path, TODAY, dt.date(2027, 1, 15)), "never a later day"
    # This one may have lost its status on December 15. The files are from before that.
    write_irs_files(
        tmp_path,
        now=[group(5, tax_year_ends_in=10, last_return=Month(2023, 7))],
        last_filed={5: Month(2023, 7)},
    )
    assert not research.find_targets(tmp_path, TODAY, dt.date(2027, 3, 15))
    assert not research.find_targets(tmp_path, MAY + dt.timedelta(days=1), MAY), "it's too late"


def test_a_draw_can_be_repeated() -> None:
    pool = [TARGET._replace(ein=f"{n:09d}") for n in range(50)]
    first = research.draw(pool, 10, seed=1)
    assert first == research.draw(reversed(pool), 10, seed=1)
    assert first != research.draw(pool, 10, seed=2)
    assert len({target.ein for target in first}) == 10


def test_places_keep_their_order_as_groups_come_and_go() -> None:
    pool = [TARGET._replace(ein=f"{n:09d}") for n in range(1000)]
    places = [research.place(target, seed=1) for target in pool]
    assert len(set(places)) == 1000
    assert max(places) < 2**63, "so the database can hold it"
    assert places == [research.place(target, seed=1) for target in pool]
    assert places != [research.place(target, seed=2) for target in pool]
    first_half = sum(place < 2**55 for place in places)
    assert 430 < first_half < 570, "each half of the range gets about half of them"


def test_the_question_gives_the_facts_on_file_and_todays_date() -> None:
    text = research.question(TARGET, TODAY)
    assert "Today is December 29, 2026" in text
    assert "Town: Oakland, CA" in text
    assert "EIN: 00-0000001" in text
    assert "Kind of group: environment" in text
    assert "https://garden.example" in text
    bare = TARGET._replace(website="", category="", second_name="")
    assert "It gave the IRS no website." in research.question(bare, TODAY)
    assert "Second name line" not in research.question(bare, TODAY)


def test_a_call_is_bounded_and_can_only_read() -> None:
    claude = FakeClaude(final(ANSWER))
    reply = research.ask(claude.client, TARGET, TODAY)
    assert reply.answer == ANSWER
    (sent,) = claude.requests
    assert sent["model"] == "claude-opus-5-6"
    assert sent["max_tokens"] == research.MAX_ANSWER_TOKENS
    assert {tool["name"]: tool["max_uses"] for tool in sent["tools"]} == {
        "web_search": research.MAX_SEARCHES,
        "web_fetch": research.MAX_PAGES,
    }, "search and page views only: nothing that can send"
    assert sent["output_config"]["format"]["schema"] == research.ANSWER_FORMAT


def test_picks_up_a_paused_turn_where_it_left_off() -> None:
    paused = message("pause_turn", "Still looking.", container="container_1")
    claude = FakeClaude(paused, final(ANSWER))
    reply = research.ask(claude.client, TARGET, TODAY)
    assert reply.answer == ANSWER
    assert claude.requests[1]["messages"][-1]["role"] == "assistant"
    assert claude.requests[1]["container"] == "container_1"
    assert reply.usage["output_tokens"] == 2_000, "both parts are paid for"


def test_gives_up_on_a_turn_that_keeps_pausing() -> None:
    claude = FakeClaude(*[message("pause_turn", "...")] * 10)
    reply = research.ask(claude.client, TARGET, TODAY)
    assert reply.answer is None
    assert len(claude.requests) == 3


@pytest.mark.parametrize(
    "response",
    [
        message("refusal", ""),
        message("max_tokens", '{"same_gr'),
        message("schema_enforcement_failed", "{}"),
        message("end_turn", "not json"),
    ],
)
def test_a_call_without_a_whole_answer_gives_none(response: Any) -> None:
    reply = research.ask(FakeClaude(response).client, TARGET, TODAY)
    assert reply.answer is None
    assert reply.cost > 0, "it's still paid for"


def test_cost_adds_up_tokens_and_searches() -> None:
    usage = {
        "input_tokens": 1_000_000,
        "cache_creation_input_tokens": 1_000_000,
        "cache_read_input_tokens": 1_000_000,
        "output_tokens": 1_000_000,
        "searches": 100,
    }
    assert claude.cost(usage) == pytest.approx(4 + 5 + 0.20 + 20 + 1)


def test_lists_every_claim_with_its_source() -> None:
    assert [claim["claim"] for claim in research.claims(ANSWER)] == ["Same town", "Met", "Contact"]
    assert len(research.claims({**ANSWER, "contact": None})) == 2


def test_a_target_survives_being_stored() -> None:
    assert Target.from_json(TARGET.to_json()) == TARGET
    assert json.loads(TARGET.to_json())["due"] == dt.date(2027, 5, 17).isoformat()
