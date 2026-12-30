"""Judge made-up websites."""

from __future__ import annotations

import datetime as dt
import re
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from made_up import DECEMBER_2023, MAY, TODAY
from test_sending import STILL
from test_visit import Web

from filed_in_time import (
    messages,
    names,
    outreach,
    pages,
    research,
    survey,
    trial,
    visit,
    websites,
)
from filed_in_time.messages import Sender
from filed_in_time.pages import Download, PageCheck, PageError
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


def site(*pages_html: str, edits: tuple[dt.date, ...] = (), is_whole: bool = True) -> Site:
    urls = ["https://garden.example", *(f"https://garden.example/{n}" for n in range(1, 9))]
    read = tuple(visit.parse(Download(*page)) for page in zip(urls, pages_html, strict=False))
    return Site(read, "https://garden.example/sitemap.xml" if edits else "", edits, is_whole)


def look(
    *pages_html: str,
    target: Target = CLUB,
    edits: tuple[dt.date, ...] = (),
    is_whole: bool = True,
) -> dict[str, Any]:
    return examine(target, site(*pages_html, edits=edits, is_whole=is_whole), TODAY)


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
        ("EXAMPLE SCHOOL P T A", "Example School P.T.A.", "Example School P.T.A."),
        ("EXAMPLE SCHOOL P T A", "The Example School PTA", "Example School PTA"),
        ("S P C A OF EXAMPLE", "S.P.C.A. of Example", "S.P.C.A. of Example"),
        ("EXAMPLE LODGE F & A M", "Example Lodge F&AM", "Example Lodge F&AM"),
        ("EXAMPLE A & M CLUB", "Example A&M Club", "Example A&M Club"),
        ("EXAMPLE A AND M CLUB", "Example A & M Club", "Example A & M Club"),
        ("U S EXAMPLE CORPS", "United States Example Corps", "United States Example Corps"),
        ("A B C EXAMPLE CLUB", "A. B. C. Example Club", "A. B. C. Example Club"),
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
    assert names.find("THE INC", "All the s words in the world") == ""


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


def test_can_quote_a_town_that_the_name_breaks_in_two() -> None:
    words = " and so on" * 9
    answer = look(
        f"{words} San Oakland Garden Club Jose {words}", target=CLUB._replace(city="SAN JOSE")
    )
    assert len(answer["same_group_evidence"][1]["quote"].split()) == 25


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
        ("Our winter sale, January 2027", "2027-01"),
        ("October 2026", "2026-10"),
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
        "\u00ab November 2026",
        "Next: January 2027",
        "Prev November 2026 | December 2026 | January 2027 Next",
        "Jobs will grow 28 percent by 2026",
        "Sales grow fast between 2023 and 2026",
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


@pytest.mark.parametrize(
    "line",
    [
        "The club has sadly closed its doors.",
        "After 30 years, we have closed our doors on May 1, 2025",
        "Our club, founded in 1994, closed its doors in 2025.",
        "Oakland Garden Club has been dissolved.",
        "Oakland Garden Club permanently closed as of July 31, 2025.",
        "Thank you for visiting. We are no longer in operation",
        "The club is no longer in existence.",
        "Our club is closing for good on March 1, 2026.",
        "Hello! In 1990 we began. This organization was officially dissolved in 2025.",
    ],
)
def test_believes_a_site_that_says_the_group_is_gone(line: str) -> None:
    answer = look(f"{GOOD}<p>{line}")
    assert outcome(answer) == "the site says the group has closed"
    assert not survey.is_usable(answer)


@pytest.mark.parametrize(
    "line",
    [
        "The mill ceased operations in 1970 and became our clubhouse.",
        "In 1987 the club closed its doors on Main Street and moved here.",
        "The cemetery's covenant was dissolved at some point.",
        "Those records no longer exist, but we met often.",
        "Registration has closed.",
        "We closed. The old theater ceased operations.",
    ],
)
def test_what_else_has_closed_does_not_matter(line: str) -> None:
    assert outcome(look(f"{GOOD}<p>{line}")) == CONTACT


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
        # A role has to be one.
        ("keyboard@garden.example info@garden.example", "info@garden.example", "the group's mail"),
        ("wheelchairs@garden.example", "wheelchairs@garden.example", "someone at the group"),
        ("directory@garden.example info@garden.example", "info@garden.example", "the group's mail"),
        ("directors@garden.example info@garden.example", "directors@garden.example", "director"),
        ("boardchair@garden.example", "boardchair@garden.example", "the chair"),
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
        f"www.{AT_GMAIL}",
        f"logo@{'2x.png'}",
        "Call (510) 555-0100",
    ],
)
def test_an_address_that_is_not_theirs_is_no_contact(text: str) -> None:
    answer = look(f"<p>Oakland Garden Club<p>May 2, 2026<p>{text}")
    assert outcome(answer) == "no address or form to write to"


@pytest.mark.parametrize(
    "notice",
    [
        "Please, no unsolicited email.",
        "We do not accept unsolicited commercial e-mail.",
        "Unsolicited offers sent by email will be deleted",
        "NO SOLICITING",
        "No spam, please!",
        "Please do not spam us.",
        "No email solicitations, please.",
        "No e-mail solicitations, please.",
        "No phone, fax or e-mail solicitations",
        "We do not accept e-mail solicitations.",
        "Soliciting is strictly prohibited.",
        "Solicitations by email are not accepted.",
        "Email solicitations will be ignored.",
        "This e-mail address may not be used for commercial purposes.",
        "Please do not send us e-mail that is unsolicited.",
        "No sales or marketing emails, please.",
        "No commercial solicitations.",
        "No phone or email solicitations.",
        "These addresses may not be used for solicitation.",
        "We do not accept solicitations by email.",
        "We don\u2019t accept any solicitations",
        "Please do not solicit us by email.",
        "Do not send us bulk email or marketing messages.",
        "Harvesting of e-mail addresses is forbidden.",
        "The email addresses on this site may not be harvested.",
        "Collecting email addresses from this website with a program is not allowed.",
        "The operator will not give, sell, or otherwise transfer addresses maintained by this "
        "website to any other party for the purposes of initiating, or enabling others to "
        "initiate, electronic mail messages.",
    ],
)
def test_leaves_people_alone_who_ask_for_it(notice: str) -> None:
    assert look(GOOD, f"<p>{notice}")["contact"] is None


@pytest.mark.parametrize(
    "line",
    [
        "We never sell your address.",
        "We collect the email addresses of those who write to us.",
        "No spam. Just our news.",
        "Harvest dinner: tickets by email",
        "Unsolicited goods welcome",
        "We never solicit donations by phone.",
        "We do not send marketing messages.",
        "These photos may not be used for commercial purposes.",
        "Solicitation during our events is prohibited.",
        "We do not spam our subscribers.",
    ],
)
def test_an_ordinary_promise_is_no_such_request(line: str) -> None:
    assert look(GOOD, f"<p>{line}")["contact"]


def test_on_a_page_of_a_bigger_site_only_a_private_mailbox_is_theirs() -> None:
    """The school's own address and form reach the school."""
    school = "<p>Oakland Garden Club<p>office@garden.example<form><textarea></textarea></form>"
    assert look(school)["contact"]["value"] == "office@garden.example"
    assert look(school, is_whole=False)["contact"] is None
    answer = look(f"{school}<p>{AT_GMAIL}", is_whole=False)
    assert answer["contact"]["value"] == AT_GMAIL
    assert "only a page of a bigger site" in answer["summary"]


@pytest.mark.parametrize(
    ("home", "elsewhere"),
    [
        # A company that hosts sites, and a school in the same state.
        ("oakland-garden-club.builder.example", "support@builder.example"),
        ("oakland-garden-club.schools.example", "office@other.schools.example"),
    ],
)
def test_a_neighbor_on_the_same_domain_is_somebody_else(home: str, elsewhere: str) -> None:
    page = visit.parse(Download(f"https://{home}", f"<p>Oakland Garden Club<p>{elsewhere}"))
    assert examine(CLUB, Site((page,)), TODAY)["contact"] is None


@pytest.mark.parametrize(
    ("address", "confidence"),
    [("robin@garden.example", "high"), (f"president.{AT_GMAIL}", "high"), (AT_GMAIL, "medium")],
)
def test_is_surest_of_a_role_or_the_groups_own_domain(address: str, confidence: str) -> None:
    contact = look(f"<p>Oakland Garden Club<p>Oakland, CA<p>{address}")["contact"]
    assert (contact["value"], contact["confidence"]) == (address, confidence)


@pytest.mark.parametrize(
    ("place", "confidence", "note"),
    [
        ("EIN 00-0000789", "high", ""),
        ("Oakland", "high", ""),
        ("Proudly serving California", "medium", "neither its town nor its tax ID"),
        ("Welcome", "medium", "neither its town nor its tax ID"),
    ],
)
def test_is_sure_only_if_the_site_shows_the_town_or_the_tax_id(
    place: str, confidence: str, note: str
) -> None:
    """A site that merely has the name can belong to somebody else by now."""
    answer = look(f"<p>Oakland Garden Club<p>{place}<p>info@garden.example")
    assert answer["contact"]["confidence"] == confidence
    assert note in answer["summary"]
    assert note or answer["summary"].endswith("gave the IRS.")


@pytest.mark.parametrize(
    "line",
    [
        "An independent guide, not affiliated with any organization.",
        "This archive is not associated with its former organizers or sponsors.",
        "This is not the original festival organization",
    ],
)
def test_believes_a_site_that_says_it_is_somebody_elses(line: str) -> None:
    answer = look(f"{GOOD}<p>{line}")
    assert outcome(answer) == "someone else runs the site now"
    assert answer["same_group_evidence"][-1]["quote"] == line
    assert not survey.is_usable(answer)


@pytest.mark.parametrize(
    "line",
    [
        "We are not affiliated with any political party.",
        "The booster club is not affiliated with the school.",
        "This is not the original building.",
    ],
)
def test_a_group_may_stand_on_its_own(line: str) -> None:
    assert outcome(look(f"{GOOD}<p>{line}")) == CONTACT


def test_two_endings_of_one_name_are_the_same_domain() -> None:
    assert websites._is_same_name("club.org", "club.com")
    assert not websites._is_same_name("club.org", "clubs.org")
    assert not websites._is_same_name("club.builder.org", "club.builder.com")
    assert not websites._is_same_name("club.or", "club.org"), "that's a typing mistake"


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
    "bit",
    [
        "a", "a-", "a.", "a@", "2026 ", "May ", "May 2026 ", "Oakland ", "Oakland Garden ",
        "St. , CA ", "A B ", "closed. ", "we closed ", "unsolicited ", "addresses ",
    ],
)  # fmt: skip
def test_judges_a_hostile_page_as_fast_as_any(bit: str) -> None:
    line = (bit * visit._LONGEST_LINE)[: visit._LONGEST_LINE]
    page = visit.Page("https://garden.example", line, (line,) * 50, (), (), False)
    started = time.perf_counter()
    examine(CLUB, Site((page,)), TODAY)
    assert time.perf_counter() - started < 5


# Reading them all


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    with open_store(tmp_path) as opened:
        yield opened


CLUBS = [CLUB._replace(ein=f"{n:09d}", website=f"https://club-{n}.example") for n in range(1, 6)]


def run(store: Store, targets: list[Target], read: Any, workers: int = 2) -> list[str]:
    """Read them, in random order number 0 and up."""
    said: list[str] = []
    in_order = list(enumerate(targets, len(store.sites())))
    websites.run(store, in_order, TODAY, workers, said.append, read)
    return said


@pytest.fixture(autouse=True)
def online(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(websites, "is_online", lambda: True)
    monkeypatch.setattr(visit, "PAUSE", 0.001)


def test_keeps_what_came_of_every_site(store: Store) -> None:
    def read(website: str) -> Site:
        if "club-1" in website:
            return site(GOOD)
        if "club-2" in website:
            raise SiteError("the site doesn't open")
        if "club-3" in website:
            raise RecursionError
        return site("<p>For sale")

    assert run(store, CLUBS, read)[-1] == "5 of 5 sites read. Contacts to check: 1"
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


def test_a_run_that_is_stopped_loses_nothing_it_has_read(store: Store) -> None:
    many = [
        CLUB._replace(ein=f"{n:09d}", website=f"https://club-{n % 150}.example")
        for n in range(1, 301)
    ]
    read = 0

    def count(website: str) -> Site:
        nonlocal read
        read += 1
        time.sleep(0.001)  # Give the other thread its turn, or this one would race ahead.
        return site("<p>For sale")

    def stop_once(text: str) -> None:
        said.append(text)
        if len(said) == 1:
            raise KeyboardInterrupt

    said: list[str] = []
    with pytest.raises(KeyboardInterrupt):
        websites.run(store, list(enumerate(many)), TODAY, 1, stop_once, count)
    assert 100 <= read < 250
    assert len(store.sites()) == read
    assert "Stopping" in said[1]


def test_stops_between_two_sites_on_one_host_too(store: Store) -> None:
    neighbors = [CLUB._replace(ein=f"{n:09d}") for n in range(1, 301)]
    read = 0

    def count(website: str) -> Site:
        nonlocal read
        read += 1
        time.sleep(0.001)
        return site("<p>For sale")

    def stop(text: str) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        websites.run(store, list(enumerate(neighbors)), TODAY, 1, stop, count)
    assert read < 250


def test_reads_the_sites_on_one_host_one_after_another(store: Store) -> None:
    neighbors = [
        "https://hosts.example/a",
        "https://hosts.example/b",
        "https://www.hosts.example/c",
    ]
    others = [f"https://club-{n}.example" for n in range(3)]
    busy: set[str] = set()
    most_at_once = 0

    def read(website: str) -> Site:
        nonlocal most_at_once
        host = website.split("/")[2].removeprefix("www.")
        assert host not in busy
        busy.add(host)
        most_at_once = max(most_at_once, len(busy))
        time.sleep(0.02)
        busy.remove(host)
        return site("<p>For sale")

    targets = [
        CLUB._replace(ein=f"{n:09d}", website=website)
        for n, website in enumerate(neighbors + others, 1)
    ]
    run(store, targets, read, workers=6)
    assert set(store.sites().values()) == {"the site doesn't show the group's name"}
    assert most_at_once > 1, "but other hosts don't have to wait"


def not_open(website: str) -> Site:
    raise SiteError(visit.NOT_OPEN)


def half_open(website: str) -> Site:
    return site("<p>For sale")._replace(missed=visit.HALF_OPEN)


@pytest.mark.parametrize("count", [1, 300])
@pytest.mark.parametrize("read", [not_open, half_open])
def test_blames_no_website_for_our_own_connection(
    store: Store, monkeypatch: pytest.MonkeyPatch, read: Callable[[str], Site], count: int
) -> None:
    targets = [
        CLUB._replace(ein=f"{n:09d}", website=f"https://club-{n}.example") for n in range(count)
    ]
    tried = []

    def slowly(website: str) -> Site:
        tried.append(website)
        time.sleep(0.001)
        return read(website)

    monkeypatch.setattr(websites, "is_online", lambda: False)
    with pytest.raises(websites.OfflineError):
        run(store, targets, slowly)
    assert not store.sites(), "they'll be read the next time"
    assert len(tried) < 150, "it soon gives up"

    monkeypatch.undo()
    monkeypatch.setattr(websites, "is_online", lambda: True)
    run(store, targets, read)
    assert len(store.sites()) == count


def test_one_site_that_opens_shows_that_we_are_online(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(websites, "is_online", lambda: pytest.fail("no need to ask"))
    run(store, CLUBS, lambda website: site("x") if "club-5" in website else not_open(website), 1)
    assert len(store.sites()) == 5


@pytest.mark.parametrize(
    ("answer", "online"), [(None, True), (PageError("404", 404), True), (PageError("?"), False)]
)
def test_an_answer_of_any_kind_means_we_are_online(
    monkeypatch: pytest.MonkeyPatch, answer: PageError | None, online: bool
) -> None:
    def download(url: str) -> Download:
        if answer:
            raise answer
        return Download(url, "")

    monkeypatch.undo()
    monkeypatch.setattr(pages, "download", download)
    assert websites.is_online() is online


def test_a_host_that_is_too_busy_is_not_asked_for_its_other_sites(store: Store) -> None:
    neighbors = [
        CLUB._replace(ein=f"{n:09d}", website=f"https://hosts.example/{n}") for n in (1, 2, 3)
    ]
    asked = []

    def read(website: str) -> Site:
        asked.append(website)
        if website.endswith("2"):
            raise SiteError(visit.TOO_BUSY)
        return site("<p>For sale")

    run(store, neighbors, read)
    assert asked == ["https://hosts.example/1", "https://hosts.example/2"]
    assert list(store.sites().values())[1:] == [visit.TOO_BUSY] * 2


@pytest.mark.parametrize("missed", ["", visit.HALF_OPEN, visit.TOO_BUSY])
def test_a_site_we_could_not_read_all_of_gets_no_final_verdict(store: Store, missed: str) -> None:
    """The contact may be on the part that's missing. If there is one, it counts."""
    without = "<p>Oakland Garden Club, Oakland<p>May 2, 2026"
    verdicts = {without: missed or "no address or form to write to", GOOD: CONTACT}
    for n, (html, how) in enumerate(verdicts.items()):
        run(store, CLUBS[n : n + 1], lambda website, html=html: site(html)._replace(missed=missed))
        assert store.sites()[CLUBS[n].ein] == how


def test_leaves_a_host_alone_for_a_moment_between_two_of_its_sites(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    pauses: list[float] = []
    monkeypatch.setattr(time, "sleep", pauses.append)
    neighbors = [
        CLUB._replace(ein=f"{n:09d}", website=f"https://hosts.example/{n}") for n in (1, 2, 3)
    ]
    run(store, neighbors, lambda website: site("<p>For sale"))
    assert pauses == [0, visit.PAUSE, visit.PAUSE]


@pytest.mark.parametrize("failing", [not_open, half_open])
def test_a_failure_while_stopping_is_nobodys_fault(
    store: Store, failing: Callable[[str], Site]
) -> None:
    """The connection may be why someone stops the run."""
    slow = threading.Event()

    def read(website: str) -> Site:
        if "club-5" in website:
            slow.wait(5)
            return failing(website)
        return site("<p>For sale")

    def stop(text: str) -> None:
        slow.set()
        if len(said) == 0:
            said.append(text)
            raise KeyboardInterrupt

    said: list[str] = []
    many = [
        CLUBS[4],
        *(CLUB._replace(ein=f"{n:09d}", website=f"https://b{n}.example") for n in range(100, 200)),
    ]
    with pytest.raises(KeyboardInterrupt):
        websites.run(store, list(enumerate(many)), TODAY, 2, stop, read)
    assert CLUBS[4].ein not in store.sites()


def test_a_site_can_be_read_again_until_it_gives_a_contact(store: Store) -> None:
    """One that didn't open can open the next time. A contact stays, whatever comes after it."""
    run(store, CLUBS[:1], not_open)
    assert store.sites() == {CLUBS[0].ein: visit.NOT_OPEN}
    run(store, CLUBS[:1], lambda website: site("<p>For sale"))
    assert store.sites() == {CLUBS[0].ein: "the site doesn't show the group's name"}
    run(store, CLUBS[:1], lambda website: site(GOOD))
    run(store, CLUBS[:1], not_open)
    assert store.sites() == {CLUBS[0].ein: CONTACT}


def test_two_runs_at_once_do_no_harm(store: Store) -> None:
    """The first contact stays."""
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
        store.findings(), Sender("Pat Example", "1 Example Street"), store.standings(), ()
    )
    assert draft.address == "info@garden.example"
    assert "Oakland Garden Club" in draft.message.body
    assert re.search(r"garden\.example", draft.message.body)


def test_a_site_several_groups_gave_belongs_to_none_of_them() -> None:
    """Even if only one of them is at risk."""
    targets = [
        CLUBS[0],
        CLUBS[1]._replace(website="http://www.Umbrella.example/"),
        CLUBS[2]._replace(website=""),
        CLUBS[3]._replace(website="https://www.facebook.com/club"),
    ]
    everyone = [
        "https://club-1.example",
        "https://umbrella.example/index.html",
        "http://www.Umbrella.example/",
    ]
    givers = Counter(visit.same_site(website) for website in everyone)
    assert websites.worth_reading(targets, givers) == [CLUBS[0]]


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
