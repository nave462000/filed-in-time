"""The filed-in-time command."""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import functools
import getpass
import os
import sys
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from filed_in_time import (
    check,
    irs,
    mail,
    messages,
    outreach,
    pace,
    parents,
    replies,
    report,
    research,
    review,
    screening,
    sending,
    snapshot,
    sources,
    survey,
    trial,
    visit,
    websites,
)
from filed_in_time.deadlines import loss_deadline
from filed_in_time.research import Target
from filed_in_time.store import Draft, Store, StoreError, open_store

if TYPE_CHECKING:
    from anthropic import Anthropic

_EXPECTED = (
    sources.DownloadError,
    sources.MissingFileError,
    irs.FormatError,
    outreach.NotesError,
    survey.BudgetError,
    StoreError,
    mail.MailError,
    trial.PlanError,
    websites.OfflineError,
    review.PortError,
    check.CheckError,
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

    own = commands.add_parser(
        "check", help="see how your own groups stand, by their tax IDs. Nothing is saved or sent"
    )
    own.add_argument(
        "given",
        nargs="+",
        metavar="EIN_OR_FILE",
        help="a tax ID (EIN), or a text or CSV file with any number of them in it",
    )
    _add_date(own, "--today", _today(), "count from this day")
    own.set_defaults(run=_check)

    fetch = commands.add_parser(
        "fetch", help="download any public file that has changed, and save this month's snapshot"
    )
    fetch.set_defaults(run=_fetch)

    totals = commands.add_parser("report", help="print totals. No group is named")
    _add_date(totals, "--today", _today(), "count from this day")
    totals.add_argument("--state", default="CA", help="a state to break out (default: CA)")
    totals.set_defaults(run=_report)

    ranking = commands.add_parser(
        "parents", help="rank parent organizations by the chapters they're likely to lose"
    )
    _add_date(ranking, "--today", _today(), "count from this day")
    _add_date(
        ranking,
        "--until",
        loss_deadline(report.BACKTEST_LAST_FILED.plus(12)).due,
        "count deadlines up to this day",
    )
    ranking.add_argument("--top", type=int, default=10, help="how many to show (default: 10)")
    output = ranking.add_mutually_exclusive_group()
    output.add_argument("--totals", action="store_true", help="name no one, so it can be published")
    _add_drafting(output, ranking, "write an email to each parent in data/parents.toml")
    ranking.set_defaults(run=_parents)

    free = commands.add_parser(
        "websites", help="look for a contact on the groups' own websites. No model, and no cost"
    )
    _add_date(free, "--today", _today(), "count from this day")
    _add_date(
        free,
        "--due",
        loss_deadline(report.BACKTEST_LAST_FILED.plus(12)).due,
        "read the sites of groups with this deadline",
    )
    free.add_argument("--state", help="only groups in this state (default: all of them)")
    free.add_argument("--limit", type=int, help="read only this many more for now")
    free.add_argument("--seed", type=int, default=2027, help="for the order (default: 2027)")
    free.add_argument(
        "--again", action="store_true", help="also try the sites again that didn't open last time"
    )
    free.add_argument("--totals", action="store_true", help="only print totals. Names no one")
    free.set_defaults(run=_websites)

    study = commands.add_parser(
        "research", help="look for a current contact for a random sample of groups, using Claude"
    )
    _add_date(study, "--today", _today(), "count from this day")
    _add_date(
        study,
        "--due",
        loss_deadline(report.BACKTEST_LAST_FILED.plus(12)).due,
        "draw from groups with this deadline",
    )
    study.add_argument("--state", default="CA", help="draw from this state (default: CA)")
    study.add_argument(
        "--sample",
        type=int,
        default=100,
        help="how many to draw in all. A bigger number adds to the ones drawn (default: 100)",
    )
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
    _add_drafting(results, study, "only write a message to each group with a contact")
    study.set_defaults(run=_research)

    page = commands.add_parser(
        "review", help="open a page on this computer to read drafts and approve or reject them"
    )
    page.add_argument("--port", type=int, default=8642, help="(default: 8642)")
    page.set_defaults(run=_review)

    post = commands.add_parser(
        "send", help="list which approved messages may go out now, and why the others can't"
    )
    post.add_argument(
        "--now", action="store_true", help="send them, if data/mail.toml says sending is on"
    )
    post.set_defaults(run=_send)

    inbox = commands.add_parser("replies", help="read what people wrote back, and sort it")
    inbox.add_argument(
        "--ask-claude",
        action="store_true",
        help="let Claude sort what needs judgment, and draft answers from the reviewed texts",
    )
    inbox.add_argument(
        "--budget",
        type=float,
        default=1.00,
        help="with --ask-claude, spend at most this many dollars now (default: 1)",
    )
    inbox.add_argument("--totals", action="store_true", help="only print totals. Names no one")
    inbox.set_defaults(run=_replies)

    test = commands.add_parser(
        "measure", help="test whether the messages help, as docs/test-plan.md sets out"
    )
    step = test.add_mutually_exclusive_group()
    step.add_argument(
        "--draw", action="store_true", help="split the groups in two at random. Works once"
    )
    step.add_argument(
        "--result",
        action="store_true",
        help=f"record who has filed, once, and print the result. From {trial.RESULT_FROM}",
    )
    test.set_defaults(run=_measure)

    speed = commands.add_parser(
        "pace", help="print how soon earlier years' groups filed without help. Names no one"
    )
    speed.add_argument(
        "--years", type=int, nargs="+", default=[2025, 2026], help="(default: 2025 2026)"
    )
    speed.set_defaults(run=_pace)
    return parser


def _add_drafting(
    choice: argparse._MutuallyExclusiveGroup, parser: argparse.ArgumentParser, description: str
) -> None:
    choice.add_argument("--draft", action="store_true", help=description)
    choice.add_argument(
        "--remind",
        action="store_true",
        help="write a reminder instead, to those who haven't answered in three weeks",
    )
    parser.add_argument(
        "--replace",
        action="store_true",
        help="start over even on drafts you've edited or decided on. Sent ones always stay",
    )


def _today() -> dt.date:
    """Today on this computer's calendar."""
    return dt.datetime.now(tz=dt.UTC).astimezone().date()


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


def _check(args: argparse.Namespace) -> None:
    eins, unread = check.tax_ids(args.given)
    check.download(args.data_dir)
    answer = check.look_up(eins, args.data_dir, args.today)
    print(check.to_text(answer, unread, args.today), end="")


def _fetch(args: argparse.Namespace) -> None:
    failures = []
    for source in (*sources.IRS, *sources.LISTS):
        try:
            cached, downloaded = sources.fetch(source, args.data_dir)
        except sources.DownloadError as error:
            failures.append(f"\n- {error}")  # The others are still worth having.
            continue
        news = "downloaded" if downloaded else "already have"
        print(f"{source.name}: {news} the copy from {cached.published}", flush=True)
        if source is sources.EPOSTCARDS:
            _save_snapshot(cached, args.data_dir)
    if failures:
        raise sources.DownloadError(f"couldn't download everything:{''.join(failures)}")


def _save_snapshot(epostcards: sources.CachedFile, data_dir: Path) -> None:
    path = snapshot.path_for(epostcards.published, data_dir)
    if not path.exists():
        snapshot.save(irs.read_filings(epostcards.path), epostcards.published, data_dir)
        print(f"snapshot saved: {path}")


def _report(args: argparse.Namespace) -> None:
    print(report.to_markdown(report.build(args.data_dir, args.today, args.state)), end="")


def _parents(args: argparse.Namespace) -> None:
    drafting = args.draft or args.remind
    notes = outreach.load_notes(args.data_dir) if drafting else []
    ranking = parents.rank(args.data_dir, args.today, args.until, is_for_messages=drafting)
    if args.totals:
        print(parents.totals_to_markdown(ranking, args.today, args.until, args.top), end="")
        return
    if not drafting:
        print(parents.to_text(ranking, args.top), end="")
        return
    screen = screening.load(args.data_dir)
    with open_store(args.data_dir) as store:
        first_sent = sending.due_a_reminder(store, args.today) if args.remind else None
        told = {d.key for d in store.drafts() if messages.is_about_the_office(d.message)}
    _save(args, outreach.draft_parents(ranking, notes, _sender(args), screen, first_sent, told))


def _sender(args: argparse.Namespace) -> messages.Sender:
    return messages.load_sender(args.data_dir)


def _save(args: argparse.Namespace, drafts: list[Draft]) -> None:
    with open_store(args.data_dir) as store:
        kept = store.save(drafts, args.replace)
    print(f"{len(drafts) - kept} drafts saved. Read them with: filed-in-time review")
    if kept:
        print(f"{kept} left alone, because you've edited, decided on or sent them.")


@contextlib.contextmanager
def _claude() -> Iterator[Anthropic]:
    """A client for the Claude API. Its errors end the program with a plain message."""
    try:
        import anthropic
    except ImportError:
        sys.exit('filed-in-time: this needs the Claude SDK. Run: pip install ".[research]"')
    try:
        yield anthropic.Anthropic(max_retries=5)
    except (anthropic.AnthropicError, TypeError) as error:
        sys.exit(f"filed-in-time: Claude API: {error}")


def _screened(args: argparse.Namespace, targets: list[Target]) -> list[Target]:
    """Drop the groups that are on one of the lists of who to leave out, and say how many."""
    screen = screening.load(args.data_dir)
    kept = [t for t in targets if not screen.reason(t.ein, t.name, t.city, t.state)]
    if left_out := len(targets) - len(kept):
        print(
            f"{left_out:,} of {len(targets):,} groups are left out, because they're on a list of "
            "who not to write to."
        )
    return kept


def _websites(args: argparse.Namespace) -> None:
    with open_store(args.data_dir) as store:
        if not args.totals:
            targets = research.find_targets(args.data_dir, args.today, args.due, args.state)
            single = _screened(args, [target for target in targets if not target.is_chapter])
            filings = irs.read_filings(sources.latest(sources.EPOSTCARDS, args.data_dir).path)
            givers = Counter(visit.same_site(f.website) for f in filings if f.website)
            readable = websites.worth_reading(single, givers)
            print(f"{len(readable):,} of {len(single):,} single groups gave a site of their own.")
            again = websites.WORTH_ANOTHER_TRY if args.again else ()
            # The random sample is left to Claude, or we couldn't tell how well Claude does.
            known = {target.ein for target in store.sample()}
            known |= {ein for ein, how in store.sites().items() if how not in again}
            in_order = sorted((research.place(target, args.seed), target) for target in readable)
            waiting = [entry for entry in in_order if entry[1].ein not in known][: args.limit]
            if waiting:
                print(f"Reading {len(waiting):,}. You can stop with Ctrl-C and go on later.")
            try:
                websites.run(store, waiting, args.today)
            except KeyboardInterrupt:
                print("\nStopped. Run the same command again to go on.")
            print("Check the contacts on the Research tab: filed-in-time review\n")
        print(websites.totals_to_markdown(store), end="")


def _research(args: argparse.Namespace) -> None:
    if args.draft or args.remind:
        with open_store(args.data_dir) as store:
            sending.refresh_standings(args.data_dir, store)
            first_sent = sending.due_a_reminder(store, args.today) if args.remind else None
            findings = store.findings()
            drafts = outreach.draft_groups(
                findings, _sender(args), store.standings(), store.left_out(), first_sent
            )
        _save(args, drafts)
        waiting = [f for f in findings if not f.hand_check and survey.is_usable(f.answer)]
        if waiting:
            print(
                f"{len(waiting)} contacts have no draft until you check them on the Research tab."
            )
        return
    with open_store(args.data_dir) as store:
        if args.totals:
            print(survey.totals_to_markdown(store), end="")
            return
        drawn = {target.ein for target in store.sample()}
        if len(drawn) < args.sample:
            targets = research.find_targets(args.data_dir, args.today, args.due, args.state)
            others = _screened(args, [target for target in targets if target.ein not in drawn])
            more = research.draw(others, args.sample - len(drawn), args.seed)
            store.save_sample(more)
            print(f"Drew {len(more)} of {len(others):,} groups, with seed {args.seed}.")
        # A group may have been drawn before it was on a list.
        targets = _screened(args, store.sample()[: args.limit])
        with _claude() as client:
            survey.run(client, store, targets, args.today, args.budget)


def _send(args: argparse.Namespace) -> None:
    today, sender = _today(), _sender(args)
    with open_store(args.data_dir) as store:
        look_up = functools.partial(sending.refresh_standings, args.data_dir, store)
        newest = look_up()
        if args.now:
            settings = mail.load_settings(args.data_dir)
            sending.check_ready(settings, sender)
            password = _password()
            _read_mailbox(store, settings, password)  # Someone may have asked us to stop.
        outlook = sending.outlook(store, today, newest, sender)
        print(sending.to_text(outlook), end="")
        if undecided := sum(store.decision(draft) is None for draft in store.drafts()):
            print(f"\nStill waiting for your decision: {undecided}. Run: filed-in-time review")
        if not args.now:
            print("\nNothing was sent. To read the mailbox and then send the emails, add --now.")
            return
        if not outlook.ready:
            return
        print()
        try:
            with mail.SmtpMailer(settings, password) as mailer:
                sending.send_all(store, mailer, outlook.ready, sender, settings, today, look_up)
        except (mail.RefusedError, OSError) as error:
            sys.exit(
                f"filed-in-time: stopped, because of a problem with the mail server: {error}\n"
                "If a message was on its way, the review page asks you whether it went out."
            )


def _replies(args: argparse.Namespace) -> None:
    with open_store(args.data_dir) as store:
        if args.totals:
            print(replies.totals_to_markdown(store), end="")
            return
        if store.sends():
            settings = mail.load_settings(args.data_dir)
            _read_mailbox(store, settings, _password())
        else:
            print("Nothing has gone out, so there are no replies to look for.")
            return
        if args.ask_claude:
            with _claude() as client:
                counts = replies.sort(client, store, _sender(args), args.budget)
            print(_counted("sorted", counts))
    print("Read them with: filed-in-time review")


def _read_mailbox(store: Store, settings: mail.Settings, password: str) -> None:
    """Take in everything that's new. If that fails, the whole command stops."""
    if not store.sends():
        return
    print("Reading the mailbox.", flush=True)
    first_day = min(send.day for send in store.sends())
    read_to = store.read_to(settings.mailbox)
    try:
        arriving = mail.read_mailbox(settings, password, first_day, read_to)
        counts = replies.collect(store, arriving, settings)
    except (mail.READ_ERROR, OSError) as error:
        sys.exit(f"filed-in-time: couldn't read the whole mailbox, so nothing goes out: {error}")
    print(_counted("new", counts))
    if unplaced := store.unplaced():
        print(f"Nothing goes out until you've said who these are about: {unplaced}")


def _measure(args: argparse.Namespace) -> None:
    today = _today()
    with open_store(args.data_dir) as store:
        if args.result and not store.results():
            newest = sending.refresh_standings(args.data_dir, store)
            trial.record_result(store, today, newest)
        if args.result:
            print(trial.to_markdown(trial.compare(store)), end="")
            return
        if not store.drawn():
            sending.refresh_standings(args.data_dir, store)
        if args.draw:
            trial.draw(store)
        print(trial.status_text(store, today), end="")


def _pace(args: argparse.Namespace) -> None:
    print("Reading seven monthly lists for each year, 400 MB each.", file=sys.stderr, flush=True)
    print(pace.to_markdown([pace.measure(year) for year in args.years]), end="")


def _counted(what: str, counts: Mapping[str, int]) -> str:
    each = ", ".join(f"{count} {name}" for name, count in counts.items())
    return f"{sum(counts.values())} {what}{': ' + each if each else ''}"


def _password() -> str:
    return os.environ.get(mail.PASSWORD_VARIABLE) or getpass.getpass("Mail password: ")


def _review(args: argparse.Namespace) -> None:
    def newest(store: Store) -> dt.date | None:
        try:
            return sending.refresh_standings(args.data_dir, store)
        except sources.MissingFileError:
            return None  # Drafts can be read without the IRS files, just not sent.

    server = review.make_server(args.data_dir, args.port, newest)
    with open_store(args.data_dir) as store:
        newest(store)  # Slow the first time after a download, so do it before anyone opens it.
    print(f"Open http://127.0.0.1:{server.server_port}/ and press Ctrl+C here when done.")
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
