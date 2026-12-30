import datetime as dt
from pathlib import Path

import pytest
from made_up import MAY, TODAY, chapter, group, head_office, write_irs_files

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
            head_office(90, "0042", name="CHESS LEAGUE", filing_code="01"),
            head_office(91, "0043", name="KITE ASSOCIATION", affiliation="8"),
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


def test_finds_head_offices_that_are_at_risk_themselves(tmp_path: Path) -> None:
    """If one loses its status, all its chapters do, even those that filed."""
    fine = Month(2025, 12)
    now = [
        head_office(90, "0042", last_return=Month(2023, 8), filing_code="01"),
        head_office(91, "0043", last_return=FILED_2023, filing_code="01"),
        head_office(92, "0044", last_return=FILED_2023, filing_code="01"),
        head_office(93, "0045", last_return=FILED_2023),
        head_office(94, "0046", last_return=FILED_2023),
        head_office(95, "0047", last_return=FILED_2023, filing_code="06"),
        head_office(96, "0048", last_return=FILED_2022),
        head_office(97, "0049", last_return=Month(2024, 12)),
        head_office(98, "0050", last_return=FILED_2023),
        *[chapter(n, f"{41 + n:04d}", last_return=fine) for n in range(1, 9)],
        *[chapter(n, "0044", last_return=fine) for n in (21, 22)],
    ]
    # Number 91 sent one long ago, 93 has filed since, and 94 has closed.
    filed = {91: Month(2015, 12), 93: Month(2025, 12), 94: FILED_2023}
    write_irs_files(tmp_path, now=now, last_filed=filed, closed=[94])
    ranking = parents.rank(tmp_path, TODAY, MAY)
    assert ranking.parents == [], "no chapter is behind itself"
    found = [(p.group_number, p.chapters, p.office and p.office.due) for p in ranking.offices]
    assert found == [("0042", 1, dt.date(2027, 1, 15)), ("0044", 3, MAY), ("0043", 1, MAY)]
    private = parents.to_text(ranking, top=3)
    assert "About to lose their own status, and all their chapters' with it:" in private
    lines = [line.split() for line in private.splitlines() if line.startswith("2027-")]
    assert [(line[0], line[1], line[-1]) for line in lines] == [
        ("2027-01-15", "0042", "1"),
        ("2027-05-17", "0044", "3"),
        ("2027-05-17", "0043", "1"),
    ]
    totals = parents.totals_to_markdown(ranking, TODAY, MAY, top=1)
    assert "about to lose their own status: 3. Their 5 chapters would lose theirs too" in totals
    assert "EXAMPLE GROUP" not in totals


@pytest.mark.parametrize(
    ("today", "found", "is_too_late"),
    [
        (dt.date(2027, 1, 14), 1, False),
        (dt.date(2027, 1, 15), 1, False),
        (dt.date(2027, 1, 16), 0, True),
    ],
)
def test_a_head_office_can_still_file_on_the_day_itself(
    tmp_path: Path, today: dt.date, found: int, is_too_late: bool
) -> None:
    now = [head_office(90, "0042", last_return=Month(2023, 8)), chapter(1, "0042")]
    write_irs_files(tmp_path, now=now, last_filed={1: FILED_2023})
    ranking = parents.rank(tmp_path, today, MAY)
    assert len(ranking.offices) == found
    assert [parent.is_too_late for parent in ranking.parents] == [is_too_late]


def test_goes_by_the_earlier_one_if_a_group_number_has_two_head_offices(tmp_path: Path) -> None:
    offices = [
        head_office(n, "0042", last_return=last)
        for n, last in ((90, FILED_2023), (91, Month(2023, 8)), (92, FILED_2023))
    ]
    write_irs_files(tmp_path, now=[*offices, chapter(1, "0042", last_return=Month(2025, 12))])
    (parent,) = parents.rank(tmp_path, TODAY, MAY).offices
    assert parent.office
    assert parent.office.due == dt.date(2027, 1, 15)


def test_a_message_names_the_earlier_day_for_a_head_office_too(tmp_path: Path) -> None:
    """It has changed its tax year. The rule says November, and its old month says May."""
    now = [head_office(90, "0042", last_return=FILED_2023, tax_year_ends_in=6), chapter(1, "0042")]
    write_irs_files(tmp_path, now=now)
    assert not parents.rank(tmp_path, TODAY, MAY).offices
    (parent,) = parents.rank(tmp_path, TODAY, MAY, is_for_messages=True).offices
    assert parent.office
    assert parent.office.due == MAY


def test_a_head_office_is_judged_by_its_newest_filing_of_any_kind(tmp_path: Path) -> None:
    """It may have sent an e-Postcard before it grew, or have changed its tax year."""
    now = [
        head_office(90, "0042", last_return=None),
        head_office(91, "0043", last_return=Month(2024, 10), tax_year_ends_in=12),
        head_office(92, "0044", last_return=None),
        *[chapter(n, f"{41 + n:04d}", last_return=Month(2025, 12)) for n in (1, 2, 3)],
    ]
    write_irs_files(tmp_path, now=now, last_filed={90: FILED_2023})
    offices = parents.rank(tmp_path, TODAY, MAY).offices
    assert [(p.group_number, p.office and p.office.due) for p in offices] == [
        ("0042", MAY),
        ("0043", MAY),
    ]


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
