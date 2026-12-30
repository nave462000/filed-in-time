"""Research a random sample of groups without passing a budget, and count what came back."""

from __future__ import annotations

import datetime as dt
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from statistics import median
from typing import TYPE_CHECKING, Any

from filed_in_time import claude, pages, research
from filed_in_time.claude import Reply
from filed_in_time.pages import PageCheck
from filed_in_time.research import Target
from filed_in_time.store import Finding, Source, Store

if TYPE_CHECKING:
    from anthropic import Anthropic

MOST_WITHOUT_ASKING = 50.00
"""Dollars. Going past this in total needs the owner's go-ahead, so the code won't."""

RESERVE = 1.00
"""Dollars held back for each call in progress, well above what any has cost."""


class BudgetError(Exception):
    """The budget asked for is more than the owner has agreed to."""


def run(
    client: Anthropic,
    store: Store,
    targets: Sequence[Target],
    today: dt.date,
    budget: float,
    workers: int = 4,
    say: Callable[[str], None] = print,
) -> None:
    """Research every group that has no answer yet.

    `budget` covers everything ever spent, including on calls that failed. No call starts unless
    the money already spent, plus a reserve for each call in progress, stays within it.
    """
    if budget > MOST_WITHOUT_ASKING:
        raise BudgetError(f"spending over ${MOST_WITHOUT_ASKING:.0f} in total needs the owner's OK")
    answered = {finding.target.ein for finding in store.findings()}
    waiting = [target for target in targets if target.ein not in answered]
    failure: BaseException | None = None
    with ThreadPoolExecutor(workers) as pool:
        running: dict[Future[tuple[Reply, dict[str, Any]]], Target] = {}
        while waiting or running:
            while (
                waiting
                and not failure
                and len(running) < workers
                and store.spent() + RESERVE * (len(running) + 1) <= budget
            ):
                target = waiting.pop(0)
                running[pool.submit(_research, client, target, today)] = target
            if not running:
                break
            for future in wait(running, return_when=FIRST_COMPLETED).done:
                target = running.pop(future)
                error = future.exception()
                if error:
                    # Stop, but let the calls still in progress finish: they're already paid for.
                    lost = RESERVE if claude.may_have_cost(error) else 0.0
                    store.record_call(target.ein, Reply(None, type(error).__name__, lost, {}, ""))
                    failure = failure or error
                    continue
                reply, checks = future.result()
                store.record_call(target.ein, reply)
                if reply.answer:
                    store.save_finding(target, reply.answer, checks)
                say(f"{_outcome(reply)}  ${reply.cost:.3f}  total ${store.spent():.2f}")
    if failure:
        raise failure
    if waiting:
        say(f"Stopped at the budget with {len(waiting)} groups still to research.")


def _research(client: Anthropic, target: Target, today: dt.date) -> tuple[Reply, dict[str, Any]]:
    reply = research.ask(client, target, today)
    return reply, check_pages(reply.answer) if reply.answer else {}


def check_pages(answer: dict[str, Any]) -> dict[str, Any]:
    """Look up every quote, and the contact itself, on the page it's said to come from."""
    checks: dict[str, Any] = {
        "claims": [pages.check(claim["url"], claim["quote"]) for claim in research.claims(answer)],
        "contact": None,
    }
    contact = answer["contact"]
    if contact and contact["kind"] in ("email", "phone"):
        checks["contact"] = pages.check(contact["evidence"]["url"], contact["value"])
    elif contact:
        opens = pages.check(contact["value"], "") is PageCheck.FOUND
        checks["contact"] = PageCheck.OPENS if opens else PageCheck.UNREADABLE
    return checks


def _outcome(reply: Reply) -> str:
    if reply.answer is None:
        return f"no answer ({reply.stop_reason})"
    contact = reply.answer["contact"]
    return f"{contact['kind']}, {contact['confidence']} confidence" if contact else "no contact"


def is_usable(answer: dict[str, Any]) -> bool:
    """A contact worth a person's time: this group, still active, and not a long shot."""
    contact = answer["contact"]
    return bool(
        contact
        and answer["same_group"] == "yes"
        and answer["activity"] == "active"
        and contact["confidence"] in ("high", "medium")
    )


def can_be_written_to(answer: dict[str, Any]) -> bool:
    """Whether the contact is usable and takes a written message."""
    return is_usable(answer) and answer["contact"]["kind"] in ("email", "web form")


def totals_to_markdown(store: Store) -> str:
    """What the research found, with no group named."""
    everything = store.findings()
    findings = [f for f in everything if f.source is Source.CLAUDE]
    in_sample = {target.ein for target in store.sample()}
    free = sum(f.source is Source.WEBSITE and f.target.ein in in_sample for f in everything)
    costs = store.costs()
    everyone = len(findings)
    usable = [f for f in findings if is_usable(f.answer)]
    unsure = [f for f in findings if f.answer["contact"] and not is_usable(f.answer)]
    nothing = [f for f in findings if not f.answer["contact"]]
    kinds = Counter(f.answer["contact"]["kind"] for f in usable)
    confidence = Counter(f.answer["contact"]["confidence"] for f in usable)
    why = Counter(_why_not(f) for f in nothing)
    quotes = Counter(check for f in findings for check in f.page_checks["claims"])
    values = Counter(f.page_checks["contact"] for f in usable)

    def line(label: str, count: int, whole: int = everyone) -> str:
        return f"| {label} | {count} | {count / whole:.0%} |" if whole else f"| {label} | 0 | |"

    lines = [
        f"# Contact research on {everyone} random groups",
        "",
        "No group is named here, on purpose.",
        "",
        *_not_asked(free),
        "| Result | Groups | Share |",
        "| --- | ---: | ---: |",
        line("**A usable contact**", len(usable)),
        *(line(f"- by {kind}", kinds[kind]) for kind in research.CONTACT_KINDS if kinds[kind]),
        line("A contact, but doubtful", len(unsure)),
        line("No contact", len(nothing)),
        *(line(f"- {reason}", count) for reason, count in why.most_common()),
        "",
        "Usable means the contact is tied to this same group, the group shows a dated sign of life "
        f"and confidence is high ({confidence['high']}) or medium ({confidence['medium']}).",
        "",
        "## Do the sources hold up?",
        "",
        "Checked by plain code, which opens each cited page and looks for the exact words.",
        "",
        "| | On the page | Not on the page | Couldn't read the page |",
        "| --- | ---: | ---: | ---: |",
        _checked("Quotes", quotes),
        _checked("Usable contacts", values),
        "",
        *hand_checked(findings),
        "## Cost",
        "",
        f"${sum(costs):.2f} for {everyone} groups: ${sum(costs) / max(1, everyone):.2f} each on "
        f"average, ${median(costs) if costs else 0:.2f} for a typical call and "
        f"${max(costs, default=0):.2f} at most. "
        f"That's ${sum(costs) / max(1, len(usable)):.2f} for each usable contact.",
        "",
    ]
    return "\n".join(lines)


def _not_asked(free: int) -> list[str]:
    if not free:
        return []
    return [
        f"Claude wasn't asked about {free} of the groups that were drawn, because their own "
        "website had already given a contact.",
        "",
    ]


def _why_not(finding: Finding) -> str:
    answer = finding.answer
    if answer["activity"] == "closed":
        return "the group has closed"
    if answer["same_group"] == "yes":
        return "found the group, but no current contact"
    return "no page that's clearly this group"


def _checked(label: str, counts: Counter[str]) -> str:
    good = counts[PageCheck.FOUND] + counts[PageCheck.OPENS]
    cells = (good, counts[PageCheck.MISSING], counts[PageCheck.UNREADABLE])
    return f"| {label} | {' | '.join(map(str, cells))} |"


def hand_checked(findings: Sequence[Finding]) -> list[str]:
    """How the findings held up when a person read their sources. Blank if nobody has."""
    checked = [f for f in findings if f.hand_check]
    if not checked:
        return []
    with_contact = [f for f in checked if f.answer["contact"]]
    wrong = sum(f.hand_check.same_group == "no" for f in checked if f.hand_check)
    by_confidence: dict[str, list[bool]] = {"high": [], "medium": [], "low": []}
    for finding in with_contact:
        # Whether the owner would rather not write to a group says nothing about its contact.
        holds = finding.hand_check is not None and finding.hand_check[:2] == ("yes", "yes")
        by_confidence[finding.answer["contact"]["confidence"]].append(holds)
    return [
        "## Checked by hand",
        "",
        f"A person read the sources behind {len(checked)} of the results, "
        f"{len(with_contact)} of them with a contact.",
        "",
        f"- Wrong group: {wrong}",
        *(
            f"- Contacts with {level} confidence that hold up: {sum(held)} of {len(held)}"
            for level, held in by_confidence.items()
            if held
        ),
        "",
        "After a random ten, those with high confidence are checked first. So these numbers don't "
        "say how all contacts would do.",
        "",
    ]
