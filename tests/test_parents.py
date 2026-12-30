import datetime as dt
from pathlib import Path

import pytest
from made_up import MAY, TODAY, chapter, group, write_irs_files

from filed_in_time import parents
from filed_in_time.deadlines import Month
from filed_in_time.parents import Parent, Ranking

FILED_2023, FILED_2022 = Month(2023, 12), Month(2022, 12)


@pytest.fixture
def ranking(tmp_path: Path) -> Ranking:
    """Three parents: a chess league, a kite association and a choir that's new to this."""
    chess = [chapter(n, "0042", city="RENO", state="NV") for n in (1, 2)]
    kites = [chapter(n, "0043", name="KITE CLUB") for n in (11, 12, 13)]
    choirs = [chapter(21, "0044", name="CHOIR CHAPTER")]
    write_irs_files(
        tmp_path,
        now=[
            group(90, name="CHESS LEAGUE", affiliation="6", group_number="0042", filing_code="01"),
            group(91, name="KITE ASSOCIATION", affiliation="8", group_number="0043"),
            chapter(92, "0043", name="KITES GROUP RETURN", filing_code="03", last_return=None),
            *chess,
            *kites,
            *choirs,
            chapter(3, "0042", last_return=Month(2025, 12)),
            chapter(4, "0042", last_return=Month(2024, 12)),
            chapter(6, "0042", last_return=Month(2024, 12), filing_code="01"),
            group(5),
        ],
        last_filed=dict.fromkeys((1, 2, 6, 11, 12, 13, 21, 5), FILED_2023) | {4: Month(2024, 12)},
        then=[chapter(n, "0042", last_return=FILED_2022) for n in (31, 32)]
        + [chapter(n, "0043", last_return=FILED_2022) for n in (41, 42, 43, 44)],
        lost=[31, 32, 41],
    )
    return parents.rank(tmp_path, TODAY, MAY)


def test_ranks_by_chapters_at_risk_times_the_share_lost_last_year(ranking: Ranking) -> None:
    assert [parent.name for parent in ranking.parents] == [
        "CHESS LEAGUE",  # 2 at risk x 2 of 2 lost
        "KITE ASSOCIATION",  # 3 at risk x 1 of 4 lost
        "CHOIR CHAPTER",  # 1 at risk x 3 of 6, the share for everyone
    ]
    expected = [parent.expected_losses(ranking.typical_share) for parent in ranking.parents]
    assert expected == [2.0, 0.75, 0.5]
    assert ranking.expected_losses(ranking.parents) == 3.25


def test_counts_only_chapters_and_only_those_due_in_time(ranking: Ranking) -> None:
    chess = ranking.parents[0]
    assert [c.group.ein for c in chess.at_risk] == ["000000001", "000000002"], "6 filed since"
    assert {c.due for c in chess.at_risk} == {MAY}
    assert (chess.chapters, chess.up_to_date) == (5, 1)


def test_counts_by_the_tax_year_a_chapter_has_now(tmp_path: Path) -> None:
    october, december = Month(2024, 10), Month(2023, 12)
    chapters = [
        chapter(1, last_return=october, tax_year_ends_in=12),  # Its old month says March 2028.
        chapter(2, last_return=december, tax_year_ends_in=6),  # Its old month says May 2027.
        chapter(3, last_return=december, tax_year_ends_in=12),
        chapter(4, last_return=Month(2023, 10), tax_year_ends_in=12),  # That was in May 2026.
        chapter(5, last_return=Month(2023, 7), tax_year_ends_in=10),  # Its old month: December 15.
    ]
    filed = {1: october, 2: december, 3: december, 4: Month(2023, 10), 5: Month(2023, 7)}
    write_irs_files(tmp_path, now=chapters, last_filed=filed)
    (parent,) = parents.rank(tmp_path, TODAY, MAY).parents
    assert [(c.group.ein, c.due) for c in parent.at_risk] == [
        ("000000001", MAY),
        ("000000003", MAY),
        ("000000005", dt.date(2027, 3, 15)),
    ]
    (parent,) = parents.rank(tmp_path, TODAY, MAY, is_for_messages=True).parents
    assert [(c.group.ein, c.due) for c in parent.at_risk] == [
        ("000000001", MAY),
        ("000000002", MAY),  # In a message, the earlier of the two counts.
        ("000000003", MAY),
    ], "number 5 has to wait for files from after December 15"


def test_spots_a_parent_set_up_to_file_group_returns(ranking: Ranking) -> None:
    chess, kites, _ = ranking.parents
    assert not chess.has_group_return_entity
    assert kites.has_group_return_entity
    assert kites.last_group_return is None
    assert kites.chapters == 3, "the entity that files for the chapters isn't one of them"


def test_a_parent_missing_from_the_list_goes_by_its_chapters_name(ranking: Ranking) -> None:
    assert ranking.parents[-1].name == "CHOIR CHAPTER"


def test_finds_where_most_chapters_are_registered(ranking: Ranking) -> None:
    assert ranking.parents[0].shared_city() == ("Reno, NV", 2)


def test_uses_the_older_file_date(ranking: Ranking) -> None:
    assert ranking.as_of == dt.date(2026, 12, 7)


def test_totals_name_no_one(ranking: Ranking) -> None:
    totals = parents.totals_to_markdown(ranking, TODAY, MAY, top=1)
    assert "| Top 1 | 1 | 2 | 2 |" in totals
    assert "| All | 3 | 6 | 3 |" in totals
    assert "The top 1 account for 62% of the expected losses." in totals
    private = parents.to_text(ranking, top=3)
    for parent in ranking.parents:
        assert parent.name in private
        assert parent.name not in totals
        assert parent.group_number not in totals


def test_a_parent_without_history_says_so() -> None:
    parent = Parent("0044", "CHOIR", at_risk=[])
    assert parent.expected_losses(0.5) == 0
