"""The filed-in-time command."""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from filed_in_time import (
    irs,
    messages,
    outreach,
    parents,
    report,
    research,
    review,
    snapshot,
    sources,
    survey,
)
from filed_in_time.deadlines import loss_deadline
from filed_in_time.store import Draft, StoreError, open_store

_EXPECTED = (
    sources.DownloadError,
    sources.MissingFileError,
    irs.FormatError,
    outreach.NotesError,
    survey.BudgetError,
    StoreError,
)


def main(argv: Sequence[str] | None = None) -> None:
    args = _parser().parse_args(argv)
    try:
        args.run(args)
    except _EXPECTED as error:
        sys.exit(f"filed-in-time: {error}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="filed-in-time", description=__doc__)
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(os.environ.get("FILED_IN_TIME_DATA", "data")),
        help="where downloads and everything private are kept (default: ./data, which git ignores)",
    )
    commands = parser.add_subparsers(required=True, metavar="COMMAND")

    fetch = commands.add_parser(
        "fetch", help="download any IRS file that has changed, and save this month's snapshot"
    )
    fetch.set_defaults(run=_fetch)

    totals = commands.add_parser("report", help="print totals. No group is named")
    _add_date(totals, "--today", dt.datetime.now(tz=dt.UTC).date(), "count from this day")
    totals.add_argument("--state", default="CA", help="a state to break out (default: CA)")
    totals.set_defaults(run=_report)

    ranking = commands.add_parser(
        "parents", help="rank parent organizations by the chapters they're likely to lose"
    )
    _add_date(ranking, "--today", dt.datetime.now(tz=dt.UTC).date(), "count from this day")
    _add_date(
        ranking,
        "--until",
        loss_deadline(report.BACKTEST_LAST_FILED.plus(12)).due,
        "count deadlines up to this day",
    )
    ranking.add_argument("--top", type=int, default=10, help="how many to show (default: 10)")
    output = ranking.add_mutually_exclusive_group()
    output.add_argument("--totals", action="store_true", help="name no one, so it can be published")
    output.add_argument(
        "--draft", action="store_true", help="write an email to each parent in data/parents.toml"
    )
    ranking.set_defaults(run=_parents)

    study = commands.add_parser(
        "research", help="look for a current contact for a random sample of groups, using Claude"
    )
    _add_date(study, "--today", dt.datetime.now(tz=dt.UTC).date(), "count from this day")
    _add_date(
        study,
        "--due",
        loss_deadline(report.BACKTEST_LAST_FILED.plus(12)).due,
        "draw from groups with this deadline",
    )
    study.add_argument("--state", default="CA", help="draw from this state (default: CA)")
    study.add_argument("--sample", type=int, default=100, help="how many to draw (default: 100)")
    study.add_argument("--seed", type=int, default=2027, help="for the draw (default: 2027)")
    study.add_argument("--limit", type=int, help="research only this many of them for now")
    study.add_argument(
        "--budget",
        type=float,
        default=5.00,
        help="stop before the total ever spent passes this many dollars (default: 5)",
    )
    results = study.add_mutually_exclusive_group()
    results.add_argument("--totals", action="store_true", help="only print totals. Names no one")
    results.add_argument(
        "--draft", action="store_true", help="only write a message to each group with a contact"
    )
    study.set_defaults(run=_research)

    page = commands.add_parser(
        "review", help="open a page on this computer to read drafts and approve or reject them"
    )
    page.add_argument("--port", type=int, default=8642, help="(default: 8642)")
    page.set_defaults(run=_review)
    return parser


def _add_date(
    parser: argparse.ArgumentParser, name: str, default: dt.date, description: str
) -> None:
    parser.add_argument(
        name,
        type=dt.date.fromisoformat,
        default=default,
        metavar="YYYY-MM-DD",
        help=f"{description} (default: {default})",
    )


def _fetch(args: argparse.Namespace) -> None:
    for source in sources.ALL:
        cached, downloaded = sources.fetch(source, args.data_dir)
        news = "downloaded" if downloaded else "already have"
        print(f"{source.name}: {news} the copy from {cached.published}", flush=True)

    epostcards = sources.latest(sources.EPOSTCARDS, args.data_dir)
    path = snapshot.path_for(epostcards.published, args.data_dir)
    if not path.exists():
        snapshot.save(irs.read_filings(epostcards.path), epostcards.published, args.data_dir)
        print(f"snapshot saved: {path}")


def _report(args: argparse.Namespace) -> None:
    print(report.to_markdown(report.build(args.data_dir, args.today, args.state)), end="")


def _parents(args: argparse.Namespace) -> None:
    notes = outreach.load_notes(args.data_dir) if args.draft else []
    ranking = parents.rank(args.data_dir, args.today, args.until)
    if args.totals:
        print(parents.totals_to_markdown(ranking, args.today, args.until, args.top), end="")
        return
    if not args.draft:
        print(parents.to_text(ranking, args.top), end="")
        return
    _save(args.data_dir, outreach.draft_parents(ranking, notes, _sender(args)))


def _sender(args: argparse.Namespace) -> messages.Sender:
    return messages.load_sender(args.data_dir)


def _save(data_dir: Path, drafts: list[Draft]) -> None:
    with open_store(data_dir) as store:
        kept = store.save(drafts)
    print(f"{len(drafts) - kept} drafts saved. Read them with: filed-in-time review")
    if kept:
        print(f"{kept} left alone, because you've edited them or decided on them.")


def _research(args: argparse.Namespace) -> None:
    if args.draft:
        with open_store(args.data_dir) as store:
            findings = store.findings()
        _save(args.data_dir, outreach.draft_groups(findings, _sender(args)))
        return
    with open_store(args.data_dir) as store:
        if args.totals:
            print(survey.totals_to_markdown(store), end="")
            return
        try:
            import anthropic
        except ImportError:
            sys.exit('filed-in-time: this needs the Claude SDK. Run: pip install ".[research]"')
        if not store.sample():
            targets = research.find_targets(args.data_dir, args.today, args.due, args.state)
            store.save_sample(research.draw(targets, args.sample, args.seed))
            print(f"Drew {len(store.sample())} of {len(targets):,} groups, with seed {args.seed}.")
        targets = store.sample()[: args.limit]
        try:
            client = anthropic.Anthropic(max_retries=5)
            survey.run(client, store, targets, args.today, args.budget)
        except (anthropic.AnthropicError, TypeError) as error:
            sys.exit(f"filed-in-time: Claude API: {error}")


def _review(args: argparse.Namespace) -> None:
    with open_store(args.data_dir):
        pass  # Report a problem with the database here, not on the page.
    server = review.make_server(args.data_dir, args.port)
    print(f"Open http://127.0.0.1:{server.server_port}/ and press Ctrl+C here when done.")
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
