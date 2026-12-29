"""The filed-in-time command."""

from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from filed_in_time import irs, report, snapshot, sources


def main(argv: Sequence[str] | None = None) -> None:
    args = _parser().parse_args(argv)
    try:
        args.run(args)
    except (sources.DownloadError, sources.MissingFileError, irs.FormatError) as error:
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
    totals.add_argument(
        "--today",
        type=dt.date.fromisoformat,
        default=dt.datetime.now(tz=dt.UTC).date(),
        metavar="YYYY-MM-DD",
        help="count deadlines in the 12 months from this day (default: today)",
    )
    totals.add_argument("--state", default="CA", help="a state to break out (default: CA)")
    totals.set_defaults(run=_report)
    return parser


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
