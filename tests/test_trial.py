"""The test plan, which has to hold even if someone would rather it didn't."""

from __future__ import annotations

import datetime as dt
import itertools
import re
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fake_claude import ANSWER
from made_up import DECEMBER_2023, MAY
from test_outreach import PAT, run
from test_research import TARGET
from test_store import DRAFT, ask_to_stop, bounce_back

from filed_in_time import outreach, sending, trial
from filed_in_time.deadlines import Month
from filed_in_time.risk import Status
from filed_in_time.sources import MissingFileError
from filed_in_time.store import (
    REMINDER,
    Draft,
    Drawn,
    Half,
    HandCheck,
    Kind,
    Result,
    Standing,
    Store,
    open_store,
)
from filed_in_time.trial import APRIL, FEBRUARY, FILES_FROM, RESULT_FROM, PlanError

PLAN = (Path(__file__).parent.parent / "docs" / "test-plan.md").read_text("utf-8")
JANUARY = dt.date(2027, 1, 11)
STILL = Standing(Status.AT_RISK, DECEMBER_2023, JANUARY)
FILED = Standing(Status.AT_RISK, Month(2026, 12), dt.date(2027, 4, 9))
GOOD = HandCheck("yes", "yes", "", JANUARY)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    with open_store(tmp_path) as opened:
        yield opened


def add(store: Store, *numbers: int, check: HandCheck | None = GOOD, **changes: object) -> None:
    """Add researched groups, each with its own address and still at risk."""
    for number in numbers:
        target = TARGET._replace(ein=f"{number:09d}")
        fields = {k: v for k, v in changes.items() if k in target._fields}
        target = target._replace(**fields)  # type: ignore[arg-type]
        contact = {**ANSWER["contact"], "value": changes.get("address", f"c{number}@x.example")}
        answer = {**ANSWER, "contact": {**contact, "kind": changes.get("kind", "email")}}
        store.save_sample([target])
        store.save_finding(target, answer, {"claims": ["found on the page"] * 3, "contact": ""})
        if check:
            store.save_hand_check(target.ein, check)
        store.save_standings({target.ein: STILL})


def halves(store: Store) -> dict[Half, int]:
    drawn = store.drawn()
    return {half: sum(group.half is half for group in drawn) for half in Half}


# Who takes part


def test_a_checked_group_is_ready(store: Store) -> None:
    add(store, 1)
    assert [finding.target.ein for finding in trial.eligible(store)] == ["000000001"]


@pytest.mark.parametrize(
    "changes",
    [
        {"check": None},
        {"check": HandCheck("yes", "no", "", JANUARY)},
        {"check": HandCheck("unsure", "yes", "", JANUARY)},
        {"is_chapter": True},
        {"due": dt.date(2027, 6, 15)},
        {"kind": "phone"},
    ],
)
def test_leaves_out_groups_the_plan_does_not_cover(
    store: Store, changes: dict[str, object]
) -> None:
    add(store, 1, **changes)  # type: ignore[arg-type]
    assert trial.eligible(store) == []


def test_leaves_out_groups_that_filed_were_written_to_or_said_stop(store: Store) -> None:
    add(store, 1, 2, 3, 4, 5)
    store.save_standings({"000000001": FILED, "000000002": STILL._replace(status=Status.CLOSED)})
    ask_to_stop(store, "group:000000003")
    bounce_back(store, "", "c4@x.example")
    assert [finding.target.ein for finding in trial.eligible(store)] == ["000000005"]
    (draft,) = outreach.draft_groups(store.findings()[4:], PAT, store.standings(), ())
    store.start_send(draft, "<1@x>")
    assert trial.eligible(store) == []
    add(store, 6, address="C5@x.example")
    assert trial.eligible(store) == [], "nor anyone at an address we've written to"
    add(store, 7, address=DRAFT.address.upper())
    store.save([DRAFT])
    assert trial.eligible(store) == [], "or may write to about a parent organization"
    add(store, 8, address="guest@x.example")
    when = dt.datetime(2027, 1, 6, tzinfo=dt.UTC)
    store.save_reply("<g@x>", "parent:0042", "guest@x.example", when, "", "Hi", Kind.OTHER, True)
    assert trial.eligible(store) == [], "or who has written to us"
    add(store, 9)
    answer = DRAFT._replace(key="answer:parent:0042:1", address="c9@x.example")
    store.save([answer])
    assert trial.eligible(store) == [], "or whom we're about to answer"


def test_leaves_out_groups_that_nobody_should_write_to(store: Store) -> None:
    add(store, 1, 2, 3)
    store.save_screening({"group:000000001": "of an order to stop", "group:000000003": ""}, JANUARY)
    store.save_hand_check("000000002", GOOD._replace(left_out=True))
    assert [finding.target.ein for finding in trial.eligible(store)] == ["000000003"]


def test_leaves_out_parent_organizations(store: Store) -> None:
    add(store, 1)
    store.save_standings({"000000001": STILL._replace(is_parent=True)})
    assert trial.eligible(store) == []


# The split


def test_splits_the_groups_evenly_and_the_same_way_every_time(tmp_path: Path) -> None:
    splits = []
    for name, order in (("a", range(1, 202)), ("b", range(201, 0, -1))):
        with open_store(tmp_path / name) as store:
            add(store, *order)
            splits.append(trial.draw(store))
            assert halves(store) == {Half.FEBRUARY: 101, Half.APRIL: 100}
    assert splits[0] == splits[1]
    assert trial.fingerprint(splits[0]) == trial.fingerprint(splits[1])
    swapped = [splits[0][0]._replace(half=Half.APRIL), *splits[0][1:]]
    swapped[1] = swapped[1]._replace(half=Half.FEBRUARY)
    if swapped != splits[0]:
        assert trial.fingerprint(swapped) != trial.fingerprint(splits[0])


def test_the_split_follows_no_pattern_in_the_groups(store: Store) -> None:
    """Whoever is next on the list must be as likely to land in the same half as in the other."""
    add(store, *range(1, 401))
    drawn = trial.draw(store)
    same = sum(a.half is b.half for a, b in itertools.pairwise(drawn))
    assert 160 < same < 240, "about half of 399"
    first = sum(group.half is Half.FEBRUARY for group in drawn[:200])
    assert 80 < first < 120, "and no half gets the older numbers"


def test_with_too_few_groups_nobody_waits(store: Store) -> None:
    add(store, *range(1, 200))
    trial.draw(store)
    assert halves(store) == {Half.FEBRUARY: 199, Half.APRIL: 0}
    assert "there's no test" in trial.status_text(store, FEBRUARY)
    with pytest.raises(PlanError, match="aren't two halves"):
        trial.record_result(store, RESULT_FROM, RESULT_FROM)


def test_groups_with_the_same_address_stay_together(store: Store) -> None:
    add(store, *range(1, 200))
    add(store, *range(300, 320), address="https://www.x.example/contact", kind="web form")
    add(store, *range(320, 340), address="https://x.example/Contact/", kind="web form")
    drawn = {group.ein: group.half for group in trial.draw(store)}
    assert len({drawn[f"{number:09d}"] for number in range(300, 340)}) == 1


def test_the_split_happens_once(store: Store) -> None:
    add(store, 1)
    trial.draw(store)
    with pytest.raises(PlanError, match="already been split"):
        trial.draw(store)
    for change in ("UPDATE draw SET half = 'April'", "DELETE FROM draw"):
        with pytest.raises(sqlite3.IntegrityError, match="once"):
            store._connection.execute(change)


def test_nothing_to_split(store: Store) -> None:
    with pytest.raises(PlanError, match="Research tab"):
        trial.draw(store)


# Who may hear when


def ready(store: Store, half: Half) -> Draft:
    """An approved message to a group in one half, with nothing else to hold it back."""
    add(store, 1, 2)
    store.save_draw(
        [Drawn("000000001", half, DECEMBER_2023), Drawn("000000002", Half.APRIL, DECEMBER_2023)]
    )
    (draft,) = outreach.draft_groups(store.findings()[:1], PAT, store.standings(), ())
    store.save([draft])
    store.save_screening({draft.key: ""}, JANUARY)
    store.approve(draft.key, draft.fingerprint)
    return draft


def why(store: Store, draft: Draft, today: dt.date) -> str:
    return " ".join(trial.reasons_to_wait(draft, store, today))


def test_nobody_hears_before_the_split(store: Store) -> None:
    add(store, 1)
    (draft,) = outreach.draft_groups(store.findings(), PAT, store.standings(), ())
    assert "until they've been split" in why(store, draft, APRIL)


def test_the_february_half_hears_from_february(store: Store) -> None:
    draft = ready(store, Half.FEBRUARY)
    assert "start to hear from us on February 1, 2027" in why(
        store, draft, FEBRUARY - dt.timedelta(days=1)
    )
    assert why(store, draft, FEBRUARY) == ""
    reasons = sending.reasons_to_wait(draft, store, FEBRUARY, JANUARY, PAT)
    assert reasons == [], "the real rules agree"


def test_the_april_half_waits_for_april_and_for_the_result(store: Store) -> None:
    draft = ready(store, Half.APRIL)
    reminder = draft._replace(key=draft.key + REMINDER)
    for message in (draft, reminder):
        assert "hears from us on April 14, 2027" in why(
            store, message, APRIL - dt.timedelta(days=1)
        )
        assert "Record the test's result first" in why(store, message, APRIL)
    assert sending.outlook(store, FEBRUARY, JANUARY, PAT).ready == []
    store.save_results([Result("000000001", False, APRIL), Result("000000002", False, APRIL)])
    assert why(store, draft, APRIL) == ""


def test_nobody_in_the_april_half_hears_early_about_another_group(store: Store) -> None:
    add(store, *range(1, 201))
    trial.draw(store)
    april = next(group for group in store.drawn() if group.half is Half.APRIL)
    add(store, 900, address=april.address.upper(), due=dt.date(2027, 6, 15))
    other = next(finding for finding in store.findings() if finding.target.ein == "000000900")
    (draft,) = outreach.draft_groups([other], PAT, store.standings(), ())
    assert "hears from us on April 14, 2027" in why(store, draft, FEBRUARY)


def test_nobody_in_the_april_half_hears_early_about_a_parent_organization(store: Store) -> None:
    add(store, *range(1, 201))
    trial.draw(store)
    april = next(group for group in store.drawn() if group.half is Half.APRIL)
    assert "hears from us on April 14, 2027" in why(
        store, DRAFT._replace(address=april.address.upper()), FEBRUARY
    )
    assert why(store, DRAFT, dt.date(2027, 1, 5)) == "", "anyone else at a parent can hear at once"
    corrected = DRAFT._replace(key=f"group:{april.ein}", address=DRAFT.address)
    store.save([corrected])
    assert "April 14" in why(store, DRAFT, FEBRUARY), "the owner has corrected the group's address"


def test_a_group_outside_the_test_can_hear_once_the_split_is_made(store: Store) -> None:
    ready(store, Half.APRIL)
    add(store, 9)
    (other,) = outreach.draft_groups(store.findings()[2:], PAT, store.standings(), ())
    assert why(store, other, FEBRUARY) == ""


# The result


def split(store: Store, february: int = 100, april: int = 100) -> None:
    groups = [(Half.FEBRUARY, n) for n in range(1, february + 1)]
    groups += [(Half.APRIL, n) for n in range(1001, 1001 + april)]
    store.save_draw([Drawn(f"{n:09d}", half, DECEMBER_2023) for half, n in groups])
    store.save_standings({f"{n:09d}": STILL for _, n in groups})


def test_records_who_filed_in_each_half_by_either_form(store: Store) -> None:
    split(store)
    longer_form = STILL._replace(status=Status.FILED_SINCE)
    store.save_standings(
        {f"{n:09d}": FILED for n in range(1, 20)}
        | {"000000020": longer_form, "000001001": FILED}
        | {"000001002": STILL._replace(status=Status.NOT_ACTIVE)}
        | {"000001003": STILL._replace(status=Status.MISSING, last_filed=None)}
    )
    trial.record_result(store, RESULT_FROM, dt.date(2027, 4, 9))
    assert trial.compare(store) == (100, 20, 100, 1, dt.date(2027, 4, 9))


@pytest.mark.parametrize(
    ("today", "files", "reason"),
    [
        (RESULT_FROM - dt.timedelta(days=1), dt.date(2027, 4, 9), "nobody looks before April 12"),
        (RESULT_FROM, FILES_FROM - dt.timedelta(days=1), "too early to show what happened"),
    ],
)
def test_nobody_sees_a_result_early(
    store: Store, today: dt.date, files: dt.date, reason: str
) -> None:
    split(store)
    with pytest.raises(PlanError, match=reason):
        trial.record_result(store, today, files)
    assert store.results() == []


def test_the_result_is_recorded_once_and_cannot_change(store: Store) -> None:
    split(store)
    trial.record_result(store, RESULT_FROM, RESULT_FROM)
    first = trial.compare(store)
    store.save_standings({"000000001": FILED})
    trial.record_result(store, MAY, MAY)
    assert trial.compare(store) == first
    for change in ("UPDATE results SET filed = 1", "DELETE FROM results"):
        with pytest.raises(sqlite3.IntegrityError, match="once"):
            store._connection.execute(change)


def test_matches_the_published_example_of_the_method() -> None:
    """56 of 70 against 48 of 80, from Newcombe's paper."""
    assert trial.difference(56, 70, 48, 80) == pytest.approx((0.2, 0.0524, 0.3339), abs=5e-5)


def test_an_interval_exists_even_when_nobody_filed() -> None:
    gap, low, high = trial.difference(0, 100, 0, 100)
    assert gap == 0
    assert -low == pytest.approx(high)
    assert high > 0


@pytest.mark.parametrize(
    ("told", "waiting", "verdict"),
    [
        (30, 8, "The messages helped."),
        (12, 8, "can't tell"),
        (8, 12, "can't tell"),
        (2, 20, "filed less often"),
    ],
)
def test_says_what_the_result_means(told: int, waiting: int, verdict: str) -> None:
    text = trial.to_markdown(trial.Comparison(100, told, 100, waiting, dt.date(2027, 4, 9)))
    assert verdict in text
    assert f"| Told in February | 100 | {told} | {told}.0% |" in text


def test_the_status_never_gives_the_result_away(store: Store) -> None:
    split(store)
    store.save_standings({f"{n:09d}": FILED for n in range(1, 42)})
    text = trial.status_text(store, RESULT_FROM)
    assert "200 groups: 100 hear in February, 100 hear in April." in text
    assert trial.fingerprint(store.drawn()) in text
    assert "41" not in text.replace(trial.fingerprint(store.drawn()), "")


# The plan people read, and the commands


def test_the_document_and_the_code_say_the_same() -> None:
    for day in (trial.DUE, FEBRUARY, APRIL, RESULT_FROM, FILES_FROM):
        assert f"{day:%B} {day.day}, {day.year}" in " ".join(PLAN.split())
    assert f"seed {trial.SEED}" in PLAN
    assert f"fewer than {trial.FEWEST} groups" in PLAN
    rows = re.findall(r"^\| (\d+)% \| (\d+) \|$", PLAN, re.MULTILINE)
    assert len(rows) == 4
    for share, groups in rows:
        assert trial.groups_needed(0.08, int(share) / 100 - 0.08) == int(groups)
    half = trial.FEWEST / 2
    assert trial.groups_needed(0.08, 0.145) < half < trial.groups_needed(0.08, 0.135), "about 22%"


def test_the_brief_was_right_about_twenty_to_thirty_percent() -> None:
    assert trial.groups_needed(0.20, 0.10) == 294


def test_the_measure_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sending, "refresh_standings", lambda data, store: RESULT_FROM)
    monkeypatch.setattr("filed_in_time.cli._today", lambda: JANUARY)
    with open_store(tmp_path) as store:
        add(store, *range(1, 201))
    run(tmp_path, "measure")
    assert "200 groups are ready" in capsys.readouterr().out
    run(tmp_path, "measure", "--draw")
    assert "100 hear in February, 100 hear in April" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="nobody looks before"):
        run(tmp_path, "measure", "--result")
    monkeypatch.setattr("filed_in_time.cli._today", lambda: RESULT_FROM)
    run(tmp_path, "measure", "--result")
    result = capsys.readouterr().out
    assert "This test can't tell" in result

    def gone(data: Path, store: Store) -> dt.date:
        raise MissingFileError

    monkeypatch.setattr(sending, "refresh_standings", gone)
    run(tmp_path, "measure", "--result")
    assert capsys.readouterr().out == result, "it can be printed later, without the IRS files"
