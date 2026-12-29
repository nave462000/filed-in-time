"""The test of whether these messages help, as docs/test-plan.md sets it out.

The plan was written before anything was sent. Having it in code as well means it can't be bent
afterwards: groups are split in two once, the April half can't hear early, and the result can't be
seen before its day or changed after it.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import math
import random
from collections import defaultdict
from typing import NamedTuple

from filed_in_time import survey
from filed_in_time.messages import long_date, same_address
from filed_in_time.risk import Status
from filed_in_time.store import Draft, Drawn, Finding, Half, Result, Store

DUE = dt.date(2027, 5, 17)
"""The test covers only groups with this deadline."""
FEBRUARY = dt.date(2027, 2, 1)
APRIL = dt.date(2027, 4, 14)
"""When each half starts to hear from us."""
RESULT_FROM = dt.date(2027, 4, 12)
"""The first day the result may be recorded. It has to be recorded before the April half hears."""
FILES_FROM = dt.date(2027, 3, 15)
"""IRS files from before this day would miss most of what February's messages led to."""
SEED = 2027
FEWEST = 200
"""With fewer groups than this, the test could only show a huge effect, so nobody has to wait."""


class PlanError(Exception):
    """Something the test plan doesn't allow."""


# Splitting the groups


def eligible(store: Store) -> list[Finding]:
    """Groups whose contact a person has checked, that still need to file, and that can wait."""
    standings, left_out = store.standings(), store.left_out()
    # Whoever has heard from us, soon will, or has written to us can't be in the half that waits.
    in_touch = {same_address(send.address) for send in store.sends()}
    in_touch |= {same_address(d.address) for d in store.drafts() if not d.key.startswith("group:")}
    in_touch |= {reply.from_address for reply in store.replies()}
    return [
        finding
        for finding in store.findings()
        if finding.holds_up
        and finding.organization_key not in left_out
        and survey.can_be_written_to(finding.answer)
        # A chapter may hear from its head office, which could have had an email from us.
        and not finding.target.is_chapter
        and finding.target.due == DUE
        and (standing := standings.get(finding.target.ein))
        # A parent organization hears from us about its chapters.
        and not standing.is_parent
        and standing.status == Status.AT_RISK
        and standing.last_filed == finding.target.last_filed
        and same_address(finding.answer["contact"]["value"]) not in in_touch
        and not store.why_never(finding.organization_key, finding.answer["contact"]["value"])
    ]


def draw(store: Store) -> list[Drawn]:
    """Split the eligible groups in two at random. This can happen only once.

    Groups that share an address go together, because the same person would hear about both. With
    too few groups for a fair comparison, everyone goes in the February half.
    """
    if store.drawn():
        raise PlanError("the groups have already been split, and that can't be done again")
    groups = {
        finding.target.ein: (finding.target, same_address(finding.answer["contact"]["value"]))
        for finding in eligible(store)
    }
    if not groups:
        raise PlanError("no group is ready. Check some contacts on the Research tab first")
    sharing = defaultdict(list)
    for ein, (_, address) in sorted(groups.items()):
        sharing[address].append(ein)
    clusters = sorted(sharing.values())
    random.Random(SEED).shuffle(clusters)  # noqa: S311
    is_test = len(groups) >= FEWEST
    drawn = [
        Drawn(
            ein,
            Half.APRIL if is_test and place % 2 else Half.FEBRUARY,
            groups[ein][0].last_filed,
            groups[ein][1],
        )
        for place, cluster in enumerate(clusters)
        for ein in cluster
    ]
    store.save_draw(drawn)
    return store.drawn()


def fingerprint(drawn: list[Drawn]) -> str:
    """Identifies the exact split without naming anyone, so it can be published beforehand."""
    lines = [f"{group.ein} {group.half} {group.last_filed}" for group in sorted(drawn)]
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def is_comparison(drawn: list[Drawn]) -> bool:
    """Whether there are two halves to compare."""
    return len({group.half for group in drawn}) == 2


def reasons_to_wait(draft: Draft, store: Store, today: dt.date) -> list[str]:
    """What the plan says about when a message may go out.

    It's about single groups. But nobody in the April half may hear early about anyone else either,
    so any message to the same address waits as well.
    """
    drawn = store.drawn()
    if draft.organization_key.startswith("group:"):
        if not drawn:
            return ["Single groups wait until they've been split for the test: docs/test-plan.md"]
        if today < FEBRUARY:
            return [f"Single groups start to hear from us on {long_date(FEBRUARY)}."]
    april = {f"group:{group.ein}" for group in drawn if group.half is Half.APRIL}
    is_in_it = draft.organization_key in april
    if not is_in_it and same_address(draft.address) not in store.april_addresses():
        return []
    if today < APRIL:
        whose = "It's in the half that hears" if is_in_it else "Its contact is also one who hears"
        return [f"{whose} from us on {long_date(APRIL)}."]
    if not store.results():
        return ["Record the test's result first: filed-in-time measure --result"]
    return []


# Measuring


def record_result(store: Store, today: dt.date, newest: dt.date) -> None:
    """Note who has filed, from the last IRS files before the April half hears. Only once.

    Every group counts in the half it was drawn into, whether or not its message arrived.
    """
    if store.results():
        return
    if not is_comparison(store.drawn()):
        raise PlanError("there aren't two halves to compare")
    if today < RESULT_FROM:
        raise PlanError(f"the plan says nobody looks before {long_date(RESULT_FROM)}")
    if newest < FILES_FROM:
        raise PlanError(
            f"the IRS files here are from {long_date(newest)}, which is too early to show what "
            "happened. Run: filed-in-time fetch"
        )
    standings = store.standings()
    results = []
    for group in store.drawn():
        now = standings.get(group.ein)
        filed = now is not None and (
            (now.last_filed is not None and now.last_filed > group.last_filed)
            or now.status == Status.FILED_SINCE
        )
        results.append(Result(group.ein, filed, newest))
    store.save_results(results)


class Comparison(NamedTuple):
    told: int
    told_filed: int
    waiting: int
    waiting_filed: int
    as_of: dt.date


def compare(store: Store) -> Comparison:
    results = {result.ein: result for result in store.results()}
    filed = {
        half: [results[group.ein].filed for group in store.drawn() if group.half is half]
        for half in Half
    }
    february, april = filed[Half.FEBRUARY], filed[Half.APRIL]
    return Comparison(
        len(february),
        sum(february),
        len(april),
        sum(april),
        next(iter(results.values())).as_of,
    )


_Z = 1.959964
"""For a 95% interval."""


def difference(a: int, of_a: int, b: int, of_b: int) -> tuple[float, float, float]:
    """The difference between two shares, and its 95% interval.

    Newcombe's method from Wilson intervals (Statistics in Medicine, 1998, method 10), which holds
    up when the shares are small.
    """
    p, p_low, p_high = _wilson(a, of_a)
    q, q_low, q_high = _wilson(b, of_b)
    return (
        p - q,
        p - q - math.hypot(p - p_low, q_high - q),
        p - q + math.hypot(p_high - p, q - q_low),
    )


def _wilson(count: int, total: int) -> tuple[float, float, float]:
    share, z2 = count / total, _Z**2
    middle = (share + z2 / (2 * total)) / (1 + z2 / total)
    reach = math.sqrt(share * (1 - share) / total + z2 / (4 * total**2)) * _Z / (1 + z2 / total)
    return share, middle - reach, middle + reach


def groups_needed(base: float, rise: float) -> int:
    """How many groups each half needs for an 80% chance of noticing a rise this big."""
    told, middle = base + rise, base + rise / 2
    spread = _Z * math.sqrt(2 * middle * (1 - middle)) + 0.841621 * math.sqrt(
        base * (1 - base) + told * (1 - told)
    )
    return math.ceil((spread / rise) ** 2)


def to_markdown(comparison: Comparison) -> str:
    """The result, with no group named."""
    c = comparison
    gap, low, high = difference(c.told_filed, c.told, c.waiting_filed, c.waiting)
    if low > 0:
        verdict = "**The messages helped.** The whole interval is above zero."
    elif high < 0:
        verdict = (
            "**Groups that heard from us filed less often.** The whole interval is below zero."
        )
    else:
        verdict = (
            "**This test can't tell whether the messages helped.** The interval includes zero."
        )
    return "\n".join(
        [
            "# Did the messages help?",
            "",
            "No group is named here, on purpose. The [plan](../docs/test-plan.md) was fixed before "
            "anything was sent.",
            "",
            f"| By the IRS files of {long_date(c.as_of)} | Groups | Had filed | Share |",
            "| --- | ---: | ---: | ---: |",
            f"| Told in February | {c.told} | {c.told_filed} | {c.told_filed / c.told:.1%} |",
            f"| Not told yet | {c.waiting} | {c.waiting_filed} | "
            f"{c.waiting_filed / c.waiting:.1%} |",
            "",
            f"The difference is {gap * 100:+.1f} points, with a 95% interval from {low * 100:+.1f} "
            f"to {high * 100:+.1f}.",
            "",
            verdict,
            "",
            "Every group counts in the half it was drawn into, whether or not its message arrived.",
            "",
        ]
    )


def status_text(store: Store, today: dt.date) -> str:
    """Where the test stands. It never says how many in each half have filed."""
    drawn = store.drawn()
    if not drawn:
        ready = len(eligible(store))
        lines = [
            f"{ready} groups are ready for the test, and it needs at least {FEWEST}.",
            "A group is ready once you've checked its contact on the Research tab.",
            "",
            f"Before {long_date(FEBRUARY)}, split them with: filed-in-time measure --draw",
        ]
    elif not is_comparison(drawn):
        lines = [
            f"With only {len(drawn)} groups there's no test. All of them can hear in February."
        ]
    else:
        sizes = ", ".join(
            f"{sum(group.half is half for group in drawn)} hear in {half}" for half in Half
        )
        lines = [
            f"{len(drawn)} groups: {sizes}.",
            f"Fingerprint of the split: {fingerprint(drawn)}",
            "",
            "The result is recorded. Print it with: filed-in-time measure --result"
            if store.results()
            else f"The result can be recorded from {long_date(RESULT_FROM)}, and has to be before "
            f"the April half hears from us on {long_date(APRIL)}.",
        ]
        if not store.results() and today >= RESULT_FROM:
            lines.append("That's now: filed-in-time fetch, then filed-in-time measure --result")
    return "\n".join(lines) + "\n"
