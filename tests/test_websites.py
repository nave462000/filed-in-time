"""Judge made-up websites."""

from __future__ import annotations

import datetime as dt
import re
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from made_up import DECEMBER_2023, MAY, TODAY
from test_sending import STILL
from test_visit import Web

from filed_in_time import messages, outreach, pages, research, survey, trial, visit, websites
from filed_in_time.messages import Sender
from filed_in_time.pages import Download, PageCheck
from filed_in_time.research import Target
from filed_in_time.store import HandCheck, Source, Store, open_store
from filed_in_time.visit import Site, SiteError
from filed_in_time.websites import CONTACT, examine, outcome

CLUB = Target(
    ein="000000789",
    name="OAKLAND GARDEN CLUB INC",
    second_name="",
    city="OAKLAND",
    state="CA",
    category="C42",
    website="https://garden.example",
    is_chapter=False,
    last_filed=DECEMBER_2023,
    due=MAY,
    as_of=dt.date(2026, 12, 7),
)
GMAIL = "gmail.com"
AT_GMAIL = f"example.garden.club@{GMAIL}"
GOOD = """<title>Oakland Garden Club</title><p>We meet at 12 Example Street, Oakland, CA 94601
<p>Plant sale: October 3, 2026<p>Write to info@garden.example"""


def site(*pages_html: str, edits: tuple[dt.date, ...] = ()) -> Site:
    urls = ["https://garden.example", *(f"https://garden.example/{n}" for n in range(1, 9))]
    read = tuple(visit.parse(Download(*page)) for page in zip(urls, pages_html, strict=False))
    return Site(read, "https://garden.example/sitemap.xml" if edits else "", edits)


def look(
    *pages_html: str, target: Target = CLUB, edits: tuple[dt.date, ...] = ()
) -> dict[str, Any]:
    return examine(target, site(*pages_html, edits=edits), TODAY)


def test_a_good_site_gives_a_contact_with_a_source_for_every_claim() -> None:
    answer = look(GOOD)
    assert outcome(answer) == CONTACT
    assert survey.can_be_written_to(answer)
    assert answer["name"] == "Oakland Garden Club"
    assert [claim["quote"] for claim in research.claims(answer)] == [
        "Oakland Garden Club",
        "We meet at 12 Example Street, Oakland, CA 94601",
        "Plant sale: October 3, 2026",
        "Write to info@garden.example",
    ]
    assert answer["activity_evidence"][0]["date"] == "2026-10-03"
    required: Any = research.ANSWER_FORMAT["required"]
    assert list(answer) == required


def test_its_quotes_pass_the_same_check_as_claudes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pages, "download", lambda url: Download(url, GOOD))
    answer = look(GOOD)
    assert survey.check_pages(answer) == websites.checks(answer)


# Whose site is it?


@pytest.mark.parametrize(
    ("name", "line", "spelled"),
    [
        ("OAKLAND GARDEN CLUB INC", "Welcome to the Oakland Garden Club!", "Oakland Garden Club"),
        ("SEA GLASS EXAMPLE", "SeaGlass Example is a gallery", "SeaGlass Example"),
        (
            "CHILDREN S MUSEUM ASSN",
            "The Children\u2019s Museum Association",
            "Children\u2019s Museum Association",
        ),
        ("US EXAMPLE CORPS", "U.S. Example Corps", "U.S. Example Corps"),
        ("UNITED STATES EXAMPLE CORPS", "Join the US Example Corps", "US Example Corps"),
        ("100 PERCENT EXAMPLE FUND", "100% Example Fund", "100% Example Fund"),
        ("FRIENDS OF ST JOHN", "Friends of Saint John", "Friends of Saint John"),
        ("A MADE UP CLUB NFP", "Home | A Made Up Club", "A Made Up Club"),
        ("JOSE MARTI SOCIETY", "José Martí Society", "José Martí Society"),
        ("BOOK AND ART FAIR", "Book & Art Fair", "Book & Art Fair"),
        ("OAKLAND GARDENERS GUILD", "Oakland Gardener Guild", "Oakland Gardener Guild"),
    ],
)
def test_knows_a_name_however_it_is_written(name: str, line: str, spelled: str) -> None:
    answer = look(f"<p>{line}", target=CLUB._replace(name=name))
    assert answer["name"] == spelled
    assert answer["same_group_evidence"][0]["quote"] == line


@pytest.mark.parametrize(
    "line",
    [
        "Garden Club of San Leandro",
        "Oakland's Garden and Flower Club",
        "oaklandgardenclub.org is for sale",
        "Write to oakland-garden-club@mail.example",
        "The Oakland",
        "",
    ],
)
def test_a_site_without_the_whole_name_is_not_theirs(line: str) -> None:
    answer = look(f"<p>{line}<p>October 3, 2026<p>info@garden.example")
    assert outcome(answer) == "the site doesn't show the group's name"
    assert answer["contact"] is None


@pytest.mark.parametrize(
    "name", ["OAKLAND GARDEN CLUB", "Oakland Garden Club \u201cthe", "oakland garden club"]
)
def test_an_odd_spelling_is_not_used_in_a_message(name: str) -> None:
    assert websites._as_written(name) is None


def test_a_name_with_nothing_to_go_by_matches_nothing() -> None:
    assert websites._find("THE INC", "All the s words in the world") == ""


@pytest.mark.parametrize(
    ("city", "state", "line"),
    [
        ("FT LAUDERDALE", "FL", "Join us in Fort Lauderdale"),
        ("E PALO ALTO", "CA", "East Palo Alto Library"),
        ("SAINT LOUIS", "MO", "Based in St. Louis"),
        ("OAKLAND", "CA", "Proudly serving California"),
        ("OAKLAND", "CA", "Berkeley, CA 94702"),
        ("OAKLAND", "CA", "EIN 00-0000789"),
    ],
)
def test_finds_where_the_group_is(city: str, state: str, line: str) -> None:
    target = CLUB._replace(name="GARDEN CLUB", city=city, state=state)
    answer = look(f"<p>Garden Club<p>{line}<p>Sale in Medford, Oregon", target=target)
    assert answer["same_group"] == "yes"
    assert answer["same_group_evidence"][1]["quote"] == line


def test_a_site_that_only_mentions_another_state_may_be_someone_elses() -> None:
    target = CLUB._replace(name="GARDEN CLUB")
    answer = look(
        "<p>Garden Club, Medford, Oregon<p>May 2, 2026<p>info@garden.example", target=target
    )
    assert answer["same_group"] == "unsure"
    assert outcome(answer) == "the site only mentions places in other states"
    assert not survey.is_usable(answer)


def test_a_town_in_the_name_counts_when_there_is_no_better_sign() -> None:
    """Otherwise a trip to another state would make the group look like someone else's."""
    answer = look("<p>Oakland Garden Club<p>Bus trip to Medford, Oregon")
    assert answer["same_group"] == "yes"


def test_says_so_when_a_site_mentions_no_place_at_all() -> None:
    target = CLUB._replace(name="GARDEN CLUB")
    answer = look("<p>Garden Club<p>May 2, 2026<p>info@garden.example", target=target)
    assert outcome(answer) == CONTACT
    assert "doesn't say where the group is" in answer["summary"]


# Is anyone still there?


@pytest.mark.parametrize(
    ("line", "date"),
    [
        ("Plant sale on Saturday, October 3rd, 2026", "2026-10-03"),
        ("Posted 3 Oct 2026", "2026-10-03"),
        ("Minutes of 10/3/2026", "2026-10-03"),
        ("2026-10-03T08:00", "2026-10-03"),
        ("August 26, 2022October 3, 2026", "2026-10-03"),
        ("Spring sale, March 2027", "2027-03"),
        ("Officers for 2026", "2026"),
    ],
)
def test_a_recent_date_is_a_sign_of_life(line: str, date: str) -> None:
    answer = look(f"<p>Oakland Garden Club<p>{line}")
    assert answer["activity"] == "active"
    assert answer["activity_evidence"][0]["date"] == date


@pytest.mark.parametrize(
    "line",
    [
        "© 2026 Oakland Garden Club. All rights reserved.",
        "Plant sale on October 3, 2024",
        "Plant sale on October 3, 2029",
        "Tuesday, December 29, 2026",  # today
        "December 2026",  # this month's calendar
        "Jobs will grow 28 percent by 2026",
        "Harvard Class of 2027",
        "2026 Example Street, Oakland",
        f"Call 510 555 {2026}",
        "2026",
    ],
)
def test_a_date_that_shows_nothing_does_not_count(line: str) -> None:
    answer = look(f"<p>Oakland Garden Club<p>{line}<p>info@garden.example")
    assert answer["activity"] == "unknown"
    assert outcome(answer) == "nothing on the site is dated in the last two years"


def test_what_has_happened_says_more_than_what_is_announced() -> None:
    answer = look(
        "<p>Oakland Garden Club<p>Gala: June 5, 2027<p>Sale: May 1, 2025<p>Tea: May 2, 2026"
    )
    assert answer["activity_evidence"][0]["date"] == "2026-05-02"


@pytest.mark.parametrize(
    ("edits", "date"),
    [
        ((dt.date(2026, 12, 29), dt.date(2026, 3, 1)), "2026-03-01"),
        ((dt.date(2026, 12, 29),), None),
        ((dt.date(2023, 3, 1),), None),
    ],
)
def test_a_recent_edit_is_a_sign_of_life_too(edits: tuple[dt.date, ...], date: str | None) -> None:
    """Some sites claim that everything changed today, so that doesn't count."""
    found = look("<p>Oakland Garden Club", edits=edits)["activity_evidence"]
    assert [claim["date"] for claim in found] == ([date] if date else [])
    assert all(claim["url"].endswith("sitemap.xml") for claim in found)


def test_believes_a_site_that_says_the_group_is_gone() -> None:
    answer = look(GOOD + "<p>The club has sadly closed its doors.")
    assert outcome(answer) == "the site says the group has closed"
    assert not survey.is_usable(answer)


# How to reach them


@pytest.mark.parametrize(
    ("text", "address", "reaches"),
    [
        ("robin@garden.example info@garden.example", "info@garden.example", "the group's mail"),
        ("info@garden.example president@garden.example", "president@garden.example", "president"),
        (f"robin@garden.example president.{AT_GMAIL}", f"president.{AT_GMAIL}", "president"),
        ("hello@garden.org.example hello@garden.example", "hello@garden.example", "mail"),
        (f"{AT_GMAIL} club@garden.example", "club@garden.example", "someone at the group"),
        (f"web@designer.example {AT_GMAIL}", AT_GMAIL, "someone at the group"),
        (f"president.{AT_GMAIL}", f"president.{AT_GMAIL}", "president"),
    ],
)
def test_picks_the_address_likeliest_to_reach_who_runs_it(
    text: str, address: str, reaches: str
) -> None:
    contact = look(f"<p>Oakland Garden Club<p>{text}")["contact"]
    assert contact["value"] == address
    assert reaches in contact["reaches"]


@pytest.mark.parametrize(
    "text",
    [
        "web@designer.example",
        "you@example.com",
        "noreply@garden.example",
        f"club@{GMAIL}",  # Gmail has no addresses this short.
        f"logo@{'2x.png'}",
        "Call (510) 555-0100",
    ],
)
def test_an_address_that_is_not_theirs_is_no_contact(text: str) -> None:
    answer = look(f"<p>Oakland Garden Club<p>May 2, 2026<p>{text}")
    assert outcome(answer) == "no address or form to write to"


def test_leaves_people_alone_who_ask_for_it() -> None:
    notice = "Please, no unsolicited email."
    assert look(GOOD, f"<p>{notice}")["contact"] is None


@pytest.mark.parametrize(
    ("address", "confidence"),
    [("robin@garden.example", "high"), (f"president.{AT_GMAIL}", "high"), (AT_GMAIL, "medium")],
)
def test_is_surest_of_a_role_or_the_groups_own_domain(address: str, confidence: str) -> None:
    contact = look(f"<p>Oakland Garden Club<p>{address}")["contact"]
    assert (contact["value"], contact["confidence"]) == (address, confidence)


def test_two_endings_of_one_name_are_the_same_domain() -> None:
    assert websites._is_same_name("club.org", "club.com")
    assert not websites._is_same_name("club.org", "clubs.org")


def test_a_form_that_sends_messages_in_the_open_will_not_do() -> None:
    form = Download("http://garden.example", "Oakland Garden Club<textarea></textarea>")
    assert examine(CLUB, Site((visit.parse(form),)), TODAY)["contact"] is None


def test_a_contact_form_will_do() -> None:
    form = '<title>Contact us</title><form><textarea name="message"></textarea></form>'
    contact = look("<p>Oakland Garden Club", form)["contact"]
    assert (contact["kind"], contact["value"]) == ("web form", "https://garden.example/1")
    assert contact["evidence"]["quote"] == "Contact us"


def test_long_lines_are_quoted_around_what_matters() -> None:
    padding = " ".join(["word"] * 60)
    answer = look(f"<p>{padding} Oakland Garden Club {padding}")
    quote = answer["same_group_evidence"][0]["quote"]
    assert len(quote.split()) == 25
    assert "Oakland Garden Club" in quote


@pytest.mark.parametrize(
    "bit", ["a", "a-", "a.", "a@", "2026 ", "May ", "Oakland ", "Oakland Garden ", "St. , CA "]
)
def test_judges_a_hostile_page_as_fast_as_any(bit: str) -> None:
    line = (bit * visit._LONGEST_LINE)[: visit._LONGEST_LINE]
    page = visit.Page("https://garden.example", line, (line,) * 200, (), (), False)
    started = time.perf_counter()
    examine(CLUB, Site((page,)), TODAY)
    assert time.perf_counter() - started < 10


# Reading them all


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    with open_store(tmp_path) as opened:
        yield opened


CLUBS = [CLUB._replace(ein=f"{n:09d}", website=f"https://club-{n}.example") for n in range(1, 6)]


def run(store: Store, targets: list[Target], read: Any) -> list[str]:
    said: list[str] = []
    websites.run(store, targets, TODAY, workers=2, say=said.append, read=read)
    return said


def test_keeps_what_came_of_every_site(store: Store) -> None:
    def read(website: str) -> Site:
        if "club-1" in website:
            return site(GOOD)
        if "club-2" in website:
            raise SiteError("the site doesn't open")
        if "club-3" in website:
            raise RecursionError
        return site("<p>For sale")

    assert run(store, CLUBS, read)[-1] == "5 of 5 sites read. 1 contacts to check."
    assert list(store.sites().values()).count("the site doesn't show the group's name") == 2
    assert store.sites()["000000002"] == "the site doesn't open"
    assert store.sites()["000000003"] == "the site can't be read"
    (finding,) = store.findings()
    assert (finding.target, finding.source) == (CLUBS[0], Source.WEBSITE)
    assert finding.page_checks == {"claims": [PageCheck.FOUND] * 4, "contact": PageCheck.FOUND}
    totals = websites.totals_to_markdown(store)
    assert "| **A contact to check** | 1 | 20% |" in totals
    assert "| - by email | 1 | 20% |" in totals
    assert not any(target.ein in totals for target in CLUBS)


def test_results_stay_in_the_order_the_groups_were_drawn(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Quick sites are read first. The first 30 results still have to be a random 30."""
    clock = (f"2026-12-29T00:00:{second:02d}+00:00" for second in range(60))
    monkeypatch.setattr("filed_in_time.store._now", lambda: next(clock))
    slow = threading.Event()

    def read(website: str) -> Site:
        if "club-1" in website:
            slow.wait(5)
        else:
            slow.set()
        return site(GOOD)

    run(store, CLUBS[:2], read)
    run(store, CLUBS[2:], read)
    assert [finding.target.ein for finding in store.findings()] == [c.ein for c in CLUBS]


def test_a_run_that_is_stopped_keeps_what_it_has_and_reads_no_more(store: Store) -> None:
    many = [CLUB._replace(ein=f"{n:09d}") for n in range(1, 301)]
    read = 0

    def count(website: str) -> Site:
        nonlocal read
        read += 1
        time.sleep(0.001)  # Give the other thread its turn, or this one would race ahead.
        return site("<p>For sale")

    def stop(text: str) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        websites.run(store, many, TODAY, 1, stop, count)
    assert len(store.sites()) == 100
    assert read < 250


def test_two_runs_at_once_do_no_harm(store: Store) -> None:
    """The first to save a site wins."""
    run(store, CLUBS[:1], lambda website: site(GOOD))
    store.save_site(CLUBS[0], 9, "the site doesn't open")
    store.save_site(CLUBS[0], 9, CONTACT, {"contact": None}, {})
    assert store.sites() == {CLUBS[0].ein: CONTACT}
    assert store.findings()[0].answer["contact"]


def test_a_checked_contact_can_be_drafted_and_drawn_like_any_other(store: Store) -> None:
    run(store, [CLUB], lambda website: site(GOOD))
    store.save_standings({CLUB.ein: STILL})
    assert not trial.eligible(store), "nobody has checked it yet"
    store.save_hand_check(CLUB.ein, HandCheck("yes", "yes", "", TODAY))
    assert [finding.target.ein for finding in trial.eligible(store)] == [CLUB.ein]
    (draft,) = outreach.draft_groups(
        store.findings(), Sender("Pat Example", "1 Example Street"), store.standings()
    )
    assert draft.address == "info@garden.example"
    assert "Oakland Garden Club" in draft.message.body
    assert re.search(r"garden\.example", draft.message.body)


def test_a_site_several_groups_gave_belongs_to_none_of_them() -> None:
    targets = [
        CLUBS[0],
        CLUBS[1]._replace(website="https://umbrella.example"),
        CLUBS[2]._replace(website="http://www.Umbrella.example/"),
        CLUBS[3]._replace(website=""),
        CLUBS[4]._replace(website="https://www.facebook.com/club"),
    ]
    assert websites.worth_reading(targets) == [CLUBS[0]]


def test_reads_a_real_site_from_the_first_page_to_the_contact(store: Store) -> None:
    web = Web(
        {
            "https://garden.example": "<title>Oakland Garden Club</title><a href=/contact>Contact",
            "https://garden.example/contact": "<p>Oakland, CA 94601<p>treasurer@garden.example",
            "https://garden.example/sitemap.xml": "<urlset><lastmod>2026-08-01</lastmod></urlset>",
        }
    )
    run(store, [CLUB], lambda website: visit.read_site(website, web, 0))
    contact = store.findings()[0].answer["contact"]
    assert contact["value"] == "treasurer@garden.example"
    assert messages.is_email_address(contact["value"])
