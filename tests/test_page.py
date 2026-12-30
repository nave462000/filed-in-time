"""The page for head offices (docs/index.html), used in a real browser.

A wrong date there could cost a group its status. So these tests open the page in Chrome, use it
like a head office would, and compare it with the Python code that everything else here uses.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import threading
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import pytest
from made_up import chapter, group, head_office, write_list
from playwright.sync_api import Browser, Error, Locator, Page, expect, sync_playwright

from filed_in_time import irs, sources
from filed_in_time.deadlines import Month, day_to_give, filing_deadline, loss_deadline

DOCS = Path(__file__).parents[1] / "docs"
TABLE = DOCS / "due-dates.js"
SCRIPTS = ("due-dates.js", "wording.js", "check.js", "page.js")
TODAY = dt.date(2026, 12, 30)


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture(scope="module")
def chrome() -> Iterator[Browser]:
    """GitHub's machines have Chrome, like most computers. CHROME can say where another one is."""
    with sync_playwright() as playwright:
        path = os.environ.get("CHROME")
        try:
            chrome = playwright.chromium.launch(
                executable_path=path, channel=None if path else "chrome"
            )
        except Error:
            if os.environ.get("CI"):
                raise
            pytest.skip("needs Chrome")
        yield chrome
        chrome.close()


@pytest.fixture(scope="module")
def site() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(DOCS)))
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()
    server.server_close()


@pytest.fixture
def page(chrome: Browser, site: str) -> Iterator[Page]:
    """The page, just opened. Whatever a test does there, nothing may break, or leave it."""
    context = chrome.new_context(
        locale="en-US",
        timezone_id="America/Los_Angeles",
        permissions=["clipboard-read", "clipboard-write"],
    )
    context.clock.set_fixed_time(dt.datetime(2026, 12, 31, 7, 59, tzinfo=dt.UTC))
    # Playwright can only choose files the older way.
    context.add_init_script("delete window.showOpenFilePicker")
    asked: list[str] = []
    broken: list[str] = []
    context.on("request", lambda request: asked.append(request.url))
    page = context.new_page()
    page.on("pageerror", lambda error: broken.append(str(error)))
    page.on("console", lambda said: broken.append(said.text) if said.type == "error" else None)
    page.goto(site)
    yield page
    assert not broken
    assert {url.removeprefix(site) for url in asked} == {"", "check.css", *SCRIPTS}
    assert page.url.partition("#")[0] == site
    context.close()


def js(page: Page, expression: str, given: object = None) -> Any:
    """The value of an expression in the page's own code. `given` is what's passed in."""
    return json.loads(page.evaluate(f"(given) => JSON.stringify({expression})", given))


def due_dates() -> str:
    """When the form for each tax year is due, by the month the year ends in."""
    months = [Month(2022, 1).plus(number) for number in range(12 * 20)]
    dates = [f'"{month}": "{filing_deadline(month).due}",' for month in months]
    lines = "\n".join(f"  {' '.join(dates[at : at + 3])}" for at in range(0, len(dates), 3))
    return f"""\
/* When the yearly form is due, for the tax year that ends in the month in front of it.
   Don't edit this. "uv run python tests/test_page.py" writes it, and a test compares them. */
const DUE_DATES = {{
{lines}
}};
"""


def test_the_due_dates_are_the_ones_this_project_works_out() -> None:
    assert TABLE.read_text() == due_dates()


def verdict(
    last: Month | None, ends_in: int, code: str, listed: dt.date, today: dt.date
) -> dict[str, str]:
    """How a chapter stands by this project's own rules, if it was still `listed` that day."""
    if code not in ("01", "02"):
        return {"status": "exempt"}
    if last is None:
        return {"status": "unknown"}
    due = day_to_give(last, ends_in, listed)
    if due < today:
        return {"status": "passed", "due": str(due)}
    long_ago = dt.date(1900, 1, 1)
    missed = [n for n in (1, 2) if day_to_give(last.plus(-12 * n), ends_in, long_ago) < today]
    return {"status": ("fine", "behind", "urgent")[len(missed)], "due": str(due)}


def test_judges_every_chapter_as_this_project_does(page: Page) -> None:
    """On the day before, on and after every deadline that matters, also if its tax year changed."""
    a_day = dt.timedelta(days=1)
    cases: list[tuple[Month | None, int, str, dt.date, dt.date]] = []
    for number in range(12 * 6):
        last = Month(2021, 1).plus(number)
        for ends_in in range(13):
            code = ("01", "02")[number % 2]
            for years in (-2, -1, 0):
                for month in {ends_in, last.month}:
                    due = loss_deadline(last.plus(12 * years), month).due
                    for today in (due - a_day, due, due + a_day):
                        cases += [(last, ends_in, code, day, today) for day in (TODAY, today)]
    cases = [case for case in cases if case[-1] >= TODAY]  # The page didn't exist before.
    cases += [(None, 12, code, TODAY, TODAY) for code in ("01", "02", "06")]
    cases += [(Month(2023, 12), 12, code, TODAY, TODAY) for code in ("00", "03", "06", "13")]
    given = [
        [
            {
                "last": str(last or ""),
                "ends": f"{month:02d}" if month else "",
                "code": code,
                "day": str(day),
            },
            str(today),
        ]
        for last, month, code, day, today in cases
    ]
    judged = js(page, "given.map(([group, today]) => judge(group, today))", given)
    assert judged == [verdict(*case) for case in cases]
    assert len(cases) > 9000


@pytest.mark.parametrize(
    ("last", "status"),
    [
        (
            "1983-12",
            "passed",
        ),  # The list really has such old ones. The day doesn't matter any more.
        ("2018-12", "passed"),
        ("2018-06", "passed"),
        ("2099-12", "unknown"),  # Somebody's typo. It must not look fine.
    ],
)
def test_gives_no_date_where_the_table_has_none(page: Page, last: str, status: str) -> None:
    group = {"last": last, "ends": "", "code": "02", "day": "2026-12-30"}
    assert js(page, 'judge(given, "2027-01-04")', group) == {"status": status}


def test_says_that_it_does_not_check_private_foundations(page: Page, tmp_path: Path) -> None:
    path = save_list(tmp_path, [*POSTS, group(60, name="VFW FOUNDATION", filing_code="00")])
    text = path.read_text()
    assert text.count(",00,0,202312,") == 1
    path.write_text(text.replace(",00,0,202312,", ",00,1,202312,"))
    choose(page, path)
    search(page, "vfw")
    page.locator("#matches button").click()
    theirs = page.locator("#result details").filter(has_text="Private foundations")
    theirs.locator("summary").click()
    expect(theirs).to_contain_text("This page doesn't check whether they have.")
    expect(theirs.get_by_role("listitem")).to_contain_text("VFW Foundation, Oakland")


def test_the_example_shows_each_way_a_chapter_can_stand(page: Page) -> None:
    """On any day, because its dates move along."""
    days = [str(TODAY + dt.timedelta(days=50 * number)) for number in range(60)]
    stand = "example(today).chapters.map((club) => judge(club, today).status)"
    found = js(page, f"given.map((today) => {stand})", days)
    assert found == [["urgent", "urgent", "unknown", "behind", "fine", "fine", "fine"]] * len(days)


def test_knows_the_latest_tax_year_that_has_ended(page: Page) -> None:
    """That's the only one the IRS's site takes."""
    cases = []
    for month in range(1, 13):
        for day in (
            dt.date(2026, 12, 31),
            dt.date(2027, 1, 1),
            dt.date(2027, 5, 31),
            dt.date(2027, 6, 1),
        ):
            years = (2025, 2026, 2027)
            ended = [y for y in years if Month(y, month).plus(1) <= (day.year, day.month)]
            cases.append((f"{month:02d}", str(day), f"{max(ended)}-{month:02d}"))
    found = js(page, "given.map(([month, today]) => latest(month, today))", [c[:2] for c in cases])
    assert found == [case[2] for case in cases]


def test_reads_the_list_like_this_project_does(page: Page, tmp_path: Path) -> None:
    groups = [
        chapter(1, name='THE "OLD" CLUB, INC', chapter="POST 12", last_return=Month(2024, 6)),
        chapter(5, tax_year_ends_in=6),
        chapter(2, last_return=None, affiliation="7", filing_code="06"),
        head_office(3),
        head_office(6, affiliation="8"),
        group(4, name="CAF\u00c9 CLUB", city="SAINT-DENIS"),
    ]
    path = write_list(tmp_path, sources.ACTIVE_LIST[0], "2026-12-07", groups)
    path.write_text(path.read_text(), "latin-1")
    text = path.read_text("latin-1")
    mine = [
        {
            "day": "2026-12-30",
            "ein": g.ein,
            "name": g.name,
            "chapter": g.chapter,
            "city": g.city,
            "state": g.state,
            "number": g.group_number,
            "isChapter": g.is_chapter,
            "isOffice": g.is_parent,
            "isFoundation": False,
            "code": g.filing_code,
            "last": str(g.last_return or ""),
            "ends": f"{g.tax_year_ends_in:02d}" if g.tax_year_ends_in else "",
        }
        for g in irs.read_groups([path])
    ]
    capitals = """({
        ...group,
        name: group.name.toUpperCase(),
        chapter: group.chapter.toUpperCase(),
        city: group.city.toUpperCase(),
    })"""
    read = "readList(given, '2026-12-30')"
    assert js(page, f"{read}.groups.map((group) => {capitals})", text) == mine
    # A spreadsheet that saves the list again drops the zeros in front, and ends lines its own way.
    saved = re.sub(r"\b0+(?=\d)", "", text).replace("\r\n", "\n")
    assert js(page, read, saved) == js(page, read, text)


def test_a_newer_copy_of_a_list_replaces_the_older_one(page: Page) -> None:
    """A group that has left the list since then mustn't come back from the old copy."""
    lists = [
        {"state": "UT", "day": "2026-12-30", "file": "new"},
        {"state": "NV", "day": "2026-11-15", "file": "other"},
        {"state": "UT", "day": "2026-10-20", "file": "old"},
    ]
    for given in (lists, lists[::-1]):
        kept = js(page, "newest(given).map((list) => list.file)", given)
        assert kept == ["other", "new"], "the newest comes last, so it wins if they disagree"


@pytest.mark.parametrize(
    ("typed", "found"),
    [
        ("Veterans of Foreign Wars", ["0011"]),
        ("vfw", ["0011"]),
        ("the VETERANS", ["0011"]),
        ("11", ["0011"]),
        ("pta", ["0022"]),  # Not the captain, whose name has these letters inside.
        ("captain cook", ["0011"]),  # The name of one post.
        ("example", ["0033"]),
        ("lions", []),
        ("of the", []),
        ("Veterans of Foreign Wars of the United States", ["0011"]),  # Most of the words fit.
        ("Foreign Legion Club", []),
        ("The American Legion", ["0044"]),  # The other American one only fits half as well.
        ("american", ["0044", "0055"]),
    ],
)
def test_finds_an_organization(page: Page, typed: str, found: list[str]) -> None:
    def member(number: int, parent: str, name: str, post: str = "", chapter: bool = True) -> object:
        ein = f"{number:09d}"
        return {"ein": ein, "name": name, "chapter": post, "number": parent, "isChapter": chapter}

    groups = [
        member(1, "0011", "Veterans of Foreign Wars Department of Nowhere", "7 Captain Cook"),
        member(2, "0011", "Veterans of Foreign Wars Department of Nowhere", "8 Main Street"),
        member(3, "0011", "Veterans of Foreign Wars", chapter=False),
        member(4, "0022", "PTA Nowhere Congress"),
        member(5, "0033", "Example Club"),
        member(6, "0000", "Example Group", chapter=False),
        member(7, "0044", "American Legion"),
        member(8, "0055", "Daughters of the American Revolution"),
    ]
    search = f"find(organizations(given), {json.dumps(typed)}).map((one) => one.number)"
    assert js(page, search, groups) == found
    sizes = js(page, "organizations(given).map((one) => [one.number, one.chapters.length])", groups)
    assert sizes == [["0011", 2], ["0022", 1], ["0033", 1], ["0044", 1], ["0055", 1]]


@pytest.mark.parametrize("typed", ["vfw", "Veterans of Foreign Wars"])
def test_finds_those_with_the_name_but_without_the_parent_organization(
    page: Page, typed: str
) -> None:
    """An office would want to know about them, and may think that they're its chapters."""

    def called(name: str, chapter: str = "", is_chapter: bool = False) -> object:
        return {"name": name, "chapter": chapter, "isChapter": is_chapter}

    groups = [
        called("VFW Post 9"),
        called("Post 12", "Veterans of Foreign Wars"),
        called("Vets of Foreign Affairs"),
        called("Veterans of Foreign Wars", is_chapter=True),
    ]
    found = js(page, f"alone(given, {json.dumps(typed)}).map((group) => group.name)", groups)
    assert found == ["VFW Post 9", "Post 12"]


def test_reads_tax_ids_out_of_whatever_is_pasted(page: Page) -> None:
    pasted = (
        "Post 7\t00-0000007\nPost 8,000000008; 00-0000007 again. Post 9: 00000009, one zero "
        "short. Not 1234567890, 555-0100, 501-555-0100 or 72201-1234."
    )
    assert js(page, "taxIds(given)", pasted) == ["000000007", "000000008", "000000009"]


# ---------------------------------------------------------------- Using it

VETERANS = "VETERANS OF FOREIGN WARS DEPARTMENT OF EXAMPLE"


def post(number: int, name: str, last: Month | None, code: str = "02") -> irs.Group:
    return chapter(
        number, name=VETERANS, chapter=name, last_return=last, filing_code=code, city="PROVO"
    )


POSTS = [
    post(1, "12 MAIN STREET", Month(2023, 12)),
    post(2, "7 OLD MILL", Month(2024, 5), code="01"),
    post(3, "30 LAKE", Month(2022, 12)),
    post(4, "31 HILL", None),
    post(5, "9 RIVER", Month(2024, 12)),
    post(6, "10 BRIDGE", Month(2025, 9)),
    post(7, "8 FIELD", Month(2025, 12)),
    post(8, "33 CHAPEL", None, code="06"),
    group(9, name="VFW POST 12 AUXILIARY", last_return=Month(2023, 12), city="PROVO"),
    group(10, name="EXAMPLE GARDEN CLUB", last_return=Month(2023, 12)),
]


def save_list(
    folder: Path,
    groups: list[irs.Group],
    name: str = "eo_ut.csv",
    day: dt.date = TODAY,
) -> Path:
    path = write_list(folder / name.replace(".", "-"), sources.ACTIVE_LIST[0], str(day), groups)
    path = path.rename(path.with_name(name))
    late = dt.datetime.combine(day, dt.time(22), ZoneInfo("America/Los_Angeles")).timestamp()
    os.utime(path, (late, late))  # In UTC, that's the next day.
    return path


def choose(page: Page, *paths: Path) -> None:
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Choose the file").click()
    chooser.value.set_files(paths)


def search(page: Page, text: str) -> list[str]:
    page.get_by_label("Type your organization's name").fill(text)
    page.wait_for_timeout(300)
    return page.locator("#matches button").all_inner_texts()


def look_up(page: Page, tmp_path: Path) -> None:
    choose(page, save_list(tmp_path, POSTS))
    assert search(page, "vfw") == ["Veterans of Foreign Wars Department of Example\n8 groups"]
    page.locator("#matches button").click()


def card(page: Page, name: str) -> Locator:
    return page.locator("#result article").filter(has=page.get_by_role("heading", name=name))


def copied(page: Page) -> str:
    return str(page.evaluate("navigator.clipboard.readText()")).replace("\r\n", "\n")


def test_from_the_file_to_who_has_to_act(page: Page, tmp_path: Path) -> None:
    look_up(page, tmp_path)
    expect(page.locator("#opened")).to_have_text(
        "eo_ut.csv: 10 groups, downloaded December 30, 2026."
    )
    result = page.locator("#result")
    expect(result.get_by_role("heading", level=2).first).to_have_text(
        "Veterans of Foreign Wars Department of Example"
    )
    assert result.locator(".summary").first.inner_text().split("\n") == [
        "Have to file soon: 2",
        "May have lost their status already: 1",
        "Nothing on the list: 1",
        "Not urgent: missed one year: 1",
        "Up to date: 2",
        "No yearly form of their own: 1",
    ]
    names = result.locator("article h4").all_inner_texts()
    assert names == [
        "12 Main Street",
        "7 Old Mill",
        "30 Lake",
        "31 Hill",
        "9 River",
        "VFW Post 12 Auxiliary",
    ]
    dates = {name: card(page, name).locator(".due").all_inner_texts() for name in names}
    assert dates == {
        "12 Main Street": ["File by May 17, 2027"],
        "7 Old Mill": [
            "File by October 15, 2027. The list says that they file a longer form, 990-EZ or 990."
        ],
        "30 Lake": [],
        "31 Hill": [],
        "9 River": ["File by May 15, 2028"],
        "VFW Post 12 Auxiliary": ["File by May 17, 2027"],
    }
    assert "downloaded on December 30, 2026" in result.inner_text()
    result.get_by_text("If a chapter has questions").click()
    answers = result.get_by_role("listitem").filter(has_text="It has filed already")
    expect(answers.get_by_role("link")).to_have_attribute("href", "https://apps.irs.gov/app/eos/")


def test_says_first_if_the_head_office_itself_is_in_danger(page: Page, tmp_path: Path) -> None:
    """Then being up to date helps no chapter. In 2026, 466 chapters lost their status that way."""
    fine = post(6, "10 BRIDGE", Month(2025, 12))
    office = head_office(50, name=VETERANS, last_return=Month(2023, 8), filing_code="01")
    choose(page, save_list(tmp_path, [fine, office]))
    search(page, "vfw")
    page.locator("#matches button").click()
    box = page.locator("#result .office")
    expect(box).to_contain_text(
        "First of all: Veterans of Foreign Wars Department of Example has to file by January 15, "
        "2027 itself. If it doesn't, all of these chapters lose their status with it"
    )
    expect(box.locator(".due")).to_contain_text("File by January 15, 2027")
    message = box.get_by_label("Message for Veterans of Foreign Wars Department of Example")
    assert "All of its chapters would lose theirs with it" in message.input_value()
    assert "Please do it this week." in message.input_value()
    page.emulate_media(media="print")
    expect(box).to_be_visible()


@pytest.mark.parametrize(
    ("office", "said"),
    [
        (head_office(50, last_return=Month(2022, 12)), "may have lost its own status"),
        (head_office(50, last_return=Month(2024, 12)), ""),
        (head_office(50), ""),
        (group(50), "Look up the head office too. It isn't on the list you opened."),
    ],
    ids=["passed", "behind", "up to date", "not on the list"],
)
def test_what_it_says_about_other_head_offices(
    page: Page, tmp_path: Path, office: irs.Group, said: str
) -> None:
    choose(page, save_list(tmp_path, [post(6, "10 BRIDGE", Month(2025, 12)), office]))
    search(page, "vfw")
    page.locator("#matches button").click()
    expect(page.locator("#result .office")).to_have_count(1 if said else 0)
    expect(page.locator("#result")).to_contain_text(said)


def test_says_where_a_date_comes_from(page: Page, tmp_path: Path) -> None:
    look_up(page, tmp_path)
    main_street = card(page, "12 Main Street")
    main_street.get_by_text("Where this date comes from").click()
    why = main_street.locator(".why").inner_text()
    assert "its last yearly form was for the tax year that ended in December 2023." in why
    assert "Here, that's May 17, 2027." in why
    main_street.get_by_role("button", name="Copy tax ID").click()
    expect(main_street.locator(".why [role=status]")).to_have_text("Copied.")
    assert copied(page) == "00-0000001"


def test_points_out_others_with_the_name(page: Page, tmp_path: Path) -> None:
    """In a test, one of them was due five months before the first chapter, and was missed."""
    look_up(page, tmp_path)
    hint = page.locator("#result > p").first
    expect(hint).to_have_text(
        'Groups with "vfw" in their name, but not listed as your chapters: 1. '
        "1 of them has to file soon. See them"
    )
    hint.get_by_role("link", name="See them").click()
    expect(page.locator("#others")).to_be_in_viewport()


def test_a_message_is_copied_with_the_changes_and_the_signature(page: Page, tmp_path: Path) -> None:
    look_up(page, tmp_path)
    main_street, old_mill = card(page, "12 Main Street"), card(page, "7 Old Mill")
    main_street.get_by_text("Message to pass on").click()
    expect(main_street).to_contain_text(
        "Subject: 12 Main Street: please file with the IRS by May 17, 2027"
    )
    main_street.get_by_role("button", name="Copy message").click()
    said = main_street.locator("details[open] [role=status]")
    expect(said).to_have_text("Copied, but it isn't signed yet.")
    written = main_street.get_by_label("Message for 12 Main Street")
    assert copied(page) == written.input_value()

    written.fill(written.input_value() + "\nSee you on Monday.\n")
    main_street.get_by_label("Sign it").fill("Pat Example\n555-0100")
    main_street.get_by_role("button", name="Copy message").click()
    expect(said).to_have_text("Copied.")
    assert copied(page).endswith("call me first.\nSee you on Monday.\n\nPat Example\n555-0100")

    old_mill.get_by_text("Message to pass on").click()
    expect(old_mill.get_by_label("Sign it")).to_have_value("Pat Example\n555-0100")
    email = old_mill.get_by_role("link", name="Open in email")
    email.evaluate("(link) => link.addEventListener('click', (event) => event.preventDefault())")
    email.click()
    link = urlsplit(str(email.get_attribute("href")))
    assert (link.scheme, link.path) == ("mailto", ""), "the office adds the address itself"
    subject = "7 Old Mill: please file with the IRS by October 15, 2027"
    expect(old_mill.locator("details[open] [role=status]")).to_contain_text("It's copied as well.")
    assert copied(page).startswith("Hello,\n\n7 Old Mill in Provo has to file")
    assert copied(page).endswith("call me first.\n\nPat Example\n555-0100")
    assert parse_qs(link.query) == {"subject": [subject], "body": [copied(page)]}


def test_opening_a_newer_copy_forgets_the_older_one(page: Page, tmp_path: Path) -> None:
    october = dt.date(2026, 10, 20)
    choose(page, save_list(tmp_path, POSTS, "eo_ut.csv", october))
    expect(page.locator("#opened")).to_have_text(
        "eo_ut.csv: 10 groups, downloaded October 20, 2026. That's an old copy. "
        "Please download a new one."
    )
    search(page, "vfw")
    page.locator("#matches button").click()
    expect(card(page, "12 Main Street")).to_be_visible()
    expect(page.locator("#result")).to_contain_text("you downloaded on October 20, 2026.")
    choose(page, save_list(tmp_path, POSTS[1:], "eo_ut (1).csv"))
    expect(page.locator("#opened")).to_have_text(
        "eo_ut (1).csv: 9 groups, downloaded December 30, 2026."
    )
    expect(page.locator("#result")).to_be_hidden()
    expect(page.locator("#matches button")).to_contain_text("7 groups")
    page.locator("#matches button").click()
    expect(card(page, "7 Old Mill")).to_be_visible()
    expect(card(page, "12 Main Street")).to_have_count(0)
    assert "October 20" not in page.locator("#result").inner_html()
    choose(page, save_list(tmp_path, POSTS, "eo_ut (old).csv", october))
    expect(page.locator("#opened .line")).to_have_text(
        [
            "eo_ut (old).csv is an older copy, so it isn't used.",
            "eo_ut (1).csv: 9 groups, downloaded December 30, 2026.",
        ]
    )


def test_several_states_can_be_open_and_other_files_are_refused(page: Page, tmp_path: Path) -> None:
    nevada = [post(20, "50 DESERT", Month(2023, 12))._replace(state="NV")]
    letter = tmp_path / "letter.csv"
    letter.write_text("Name,Phone\nPat,none\n")
    utah = save_list(tmp_path, POSTS)
    choose(page, utah, letter, save_list(tmp_path, nevada, "eo_nv.csv"))
    expect(page.locator("#opened .line")).to_have_text(
        [
            "letter.csv isn't the IRS's list. Look for a file whose name starts with eo_ and ends "
            "in .csv.",
            "eo_ut.csv: 10 groups, downloaded December 30, 2026.",
            "eo_nv.csv: 1 group, downloaded December 30, 2026.",
        ]
    )
    assert search(page, "vfw") == ["Veterans of Foreign Wars Department of Example\n9 groups"]


def test_pasted_tax_ids_and_the_enter_key(page: Page, tmp_path: Path) -> None:
    choose(page, save_list(tmp_path, POSTS))
    assert search(page, "00-0000001\n00-0000010\n00-0000099") == ["The groups you pasted\n2 groups"]
    expect(page.locator("#matches")).to_contain_text("Not on the list you opened: 00-0000099.")
    box = page.get_by_label("Type your organization's name")
    box.fill("vfw")
    box.press("Enter")
    expect(card(page, "12 Main Street")).to_be_visible()
    box.fill("lions")
    box.press("Enter")
    expect(page.locator("#matches")).to_contain_text("Nothing fits.")
    expect(box).to_have_value("lions")
    assert search(page, "One of ours: 000000001") == [
        "Veterans of Foreign Wars Department of Example\n8 groups",
        "Only 12 Main Street\n1 group",
    ]


def test_says_so_if_too_many_others_have_the_name(page: Page, tmp_path: Path) -> None:
    others = [group(number, name=f"VFW POST {number}") for number in range(100, 301)]
    choose(page, save_list(tmp_path, [*POSTS, *others]))
    search(page, "vfw")
    page.locator("#matches button").click()
    expect(page.locator("#result > p").first).to_have_text(
        'Groups with "vfw" in their name, but not listed as your chapters: 202. '
        "Type more of the name to see fewer of them."
    )
    expect(page.locator("#others")).to_have_count(0)


def test_names_are_only_ever_text(page: Page, tmp_path: Path) -> None:
    evil = "<IMG SRC=X ONERROR=ALERT(1)>"
    choose(page, save_list(tmp_path, [post(1, evil, Month(2023, 12))]))
    search(page, "vfw")
    page.locator("#matches button").click()
    expect(page.locator("#result h4")).to_have_text("<img Src=x Onerror=alert(1)>")
    expect(page.locator("img")).to_have_count(0)


def test_everyone_is_on_the_printed_list(page: Page, tmp_path: Path) -> None:
    look_up(page, tmp_path)
    page.evaluate("dispatchEvent(new Event('beforeprint'))")
    page.emulate_media(media="print")
    result = page.locator("#result")
    for name in ("12 Main Street", "10 Bridge", "33 Chapel", "VFW Post 12 Auxiliary"):
        expect(result.get_by_text(name).first).to_be_visible()
    text = result.inner_text()
    assert text.index("8 Field") < text.index("10 Bridge"), "in the order of their numbers"
    assert "Print this list" not in text
    assert "Message to pass on" not in text


def test_a_page_that_stays_open_knows_when_a_deadline_has_passed(
    page: Page, tmp_path: Path
) -> None:
    choose(page, save_list(tmp_path, POSTS))
    search(page, "vfw")
    result = page.locator("#result .summary").first
    page.locator("#matches button").click()
    expect(result).to_contain_text("May have lost their status already: 1")
    page.context.clock.set_fixed_time(dt.datetime(2027, 5, 18, 15, tzinfo=dt.UTC))
    page.locator("#matches button").click()
    expect(result).to_contain_text("May have lost their status already: 2")


def test_the_example_opens_without_a_file(page: Page) -> None:
    page.get_by_role("button", name="See an example first").click()
    expect(page.locator("#result .office")).to_have_count(0)
    result = page.locator("#result")
    expect(result).to_contain_text("These clubs are made up.")
    expect(result.get_by_label("Message for Maple Street Garden Club")).to_be_visible()
    expect(result.locator(".message:visible")).to_have_count(1)
    result.get_by_role("button", name="Check your own chapters").click()
    expect(result).to_be_hidden()
    expect(page.get_by_label("State")).to_be_focused()


def test_the_download_comes_from_the_irs(page: Page) -> None:
    link = page.get_by_role("link", name="Download from irs.gov")
    expect(link).to_be_hidden()
    states = page.get_by_label("State")
    assert states.locator("option").count() == 1 + 53
    for state, code in (("Utah", "ut"), ("District of Columbia", "dc"), ("Everywhere else", "xx")):
        states.select_option(state)
        expect(link).to_have_attribute("href", f"https://www.irs.gov/pub/irs-soi/eo_{code}.csv")
        expect(page.locator("#filename")).to_have_text(f"eo_{code}.csv")
    expect(page.locator("#save")).to_be_hidden()
    states.select_option("Choose")
    expect(link).to_be_hidden()


@pytest.mark.parametrize(
    "browser",
    [
        "(Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
        "Version/26.6 Safari/605.1.15",
        "(iPhone; CPU iPhone OS 26_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
        "CriOS/159.0.8154.112 Mobile/15E148 Safari/604.1",
    ],
    ids=["Safari", "Chrome on an iPhone"],
)
def test_says_how_to_save_the_list_where_the_browser_would_only_show_it(
    chrome: Browser, site: str, browser: str
) -> None:
    page = chrome.new_page(user_agent=f"Mozilla/5.0 {browser}")
    page.goto(site)
    page.get_by_label("State").select_option("Utah")
    expect(page.locator("#save")).to_be_visible()
    expect(page.locator("#save")).to_contain_text("choose Download Linked File")
    expect(page.locator("#download")).to_have_attribute("target", "_blank")
    page.close()


def test_a_blocked_file_window_falls_back_to_the_older_one(chrome: Browser, site: str) -> None:
    page = chrome.new_page()
    page.add_init_script(
        "window.showOpenFilePicker = async () => { throw new DOMException('', 'SecurityError'); }"
    )
    page.goto(site)
    with page.expect_file_chooser():
        page.get_by_role("button", name="Choose the file").click()
    page.close()


def test_offers_to_answer_by_email_only_once_there_is_someone_to_answer(
    chrome: Browser, site: str
) -> None:
    script = (DOCS / "page.js").read_text()
    empty = 'const OWNER = { name: "", email: "" };'
    assert empty in script
    filled = script.replace(empty, 'const OWNER = { name: "Pat", email: "page@filed.example" };')
    page = chrome.new_page()
    page.goto(site)
    page.get_by_label("State").select_option("Utah")
    expect(page.locator("#ask")).to_be_hidden()
    expect(page.locator("#who")).to_be_hidden()
    page.route(
        "**/page.js", lambda route: route.fulfill(body=filled, content_type="text/javascript")
    )
    page.reload()
    page.get_by_label("State").select_option("Utah")
    expect(page.locator("#who")).to_contain_text("This page is run by Pat.")
    link = urlsplit(str(page.get_by_role("link", name="Ask us by email").get_attribute("href")))
    assert (link.scheme, link.path) == ("mailto", "page@filed.example")
    fields = re.findall(r"^(.*):$", parse_qs(link.query)["body"][0], re.MULTILINE)
    assert fields == ["Our organization", "Our state", "Our website"]
    page.close()


# ---------------------------------------------------------------- What it says

POST = {
    "day": "2026-12-30",
    "ends": "12",
    "ein": "000000007",
    "name": "Example Veterans",
    "chapter": "7 Main Street",
    "city": "Provo",
    "last": "2023-12",
    "code": "02",
}


def test_asks_for_the_latest_year_by_the_month_it_ends_in_now(page: Page) -> None:
    given = [POST | {"ends": "06"}, {"status": "urgent", "due": "2027-05-17"}, "2027-01-04"]
    assert "Today, that's the one ending June 2026." in js(page, "write(...given).body", given)


@pytest.mark.parametrize(("code", "is_foundation"), [("0", False), ("1", True), ("", False)])
def test_only_the_irs_says_who_is_a_private_foundation(
    page: Page, tmp_path: Path, code: str, is_foundation: bool
) -> None:
    text = save_list(tmp_path, [group(1, last_return=Month(2023, 12))]).read_text()
    assert text.count(",02,0,202312,") == 1
    text = text.replace(",02,0,202312,", f",02,{code},202312,")
    read = js(page, "readList(given, '2026-12-30').groups[0].isFoundation", text)
    assert read is is_foundation


@pytest.mark.parametrize("status", ["urgent", "behind", "passed", "unknown"])
def test_writes_a_message_for_a_chapter(page: Page, status: str) -> None:
    given = [POST, {"status": status, "due": "2027-05-17"}, "2027-01-04"]
    message = js(page, "write(...given)", given)
    subject, body = message["subject"], message["body"]
    assert "7 Main Street" in subject
    assert "7 Main Street in Provo" in body
    assert "Your tax ID (EIN) is 00-0000007" in body
    assert "copied on December 30, 2026" in body, "it says how old the facts are"
    assert body.endswith("call me first.")
    is_late = status in ("urgent", "behind")
    assert ("with the IRS by May 17, 2027, or it" in body) is is_late
    assert ("Today, that's the one ending December 2026." in body) is is_late
    assert ("Please do it in the next few weeks." in body) is is_late
    assert ("If the status is still there, please file right away." in body) is (status == "passed")
    assert ("since your tax year that ended in December 2023" in body) is (status != "unknown")
    assert not re.search(r"[{}]|undefined|Invalid", subject + body)
    links = re.findall(r"https?://\S+", body)
    assert links
    assert all(re.match(r"https://(www|apps)\.irs\.gov/", link) for link in links)


def test_an_email_link_is_never_too_long_to_open(page: Page) -> None:
    start = "mailto:?subject=Hello&body="
    fits = "x" * (2040 - len(start))
    links = js(page, "given.map((body) => mail('', 'Hello', body))", [fits, fits + "x"])
    assert links == [start + fits, "mailto:?subject=Hello"]


@pytest.mark.parametrize("status", ["urgent", "behind", "passed", "unknown"])
def test_an_email_has_its_text_for_names_as_long_as_most_real_ones(page: Page, status: str) -> None:
    """Of the chapters close to losing their status, nine in ten have shorter ones."""
    name, city = "Veterans of Example Post 1234 Unit", "Philadelphia"
    signature = "Pat Example, State Adjutant\nVeterans of Example, State Department\n801-555-0100"
    given = [POST | {"chapter": name, "city": city}, {"status": status, "due": "2027-09-15"}]
    message = js(page, "write(...given)", [*given, "2027-01-04"])
    whole = [message["subject"], f"{message['body']}\n\n{signature}"]
    link = urlsplit(js(page, "mail('', ...given)", whole))
    assert parse_qs(link.query) == {"subject": [whole[0]], "body": [whole[1]]}


def test_a_group_without_a_chapter_name_goes_by_its_own(page: Page) -> None:
    given = [POST | {"chapter": ""}, {"status": "unknown"}, "2027-01-04"]
    body = js(page, "write(...given).body", given)
    assert "When did Example Veterans in Provo last file" in body


def test_what_the_messages_say_was_checked() -> None:
    """If you change the wording, check it against the irs.gov pages it links to, and then this."""
    checked = "08d327d4cd5a5aed6121a77d13b2c10cc632dd68a38f27bf4f4917be2b4fccda"
    assert hashlib.sha256((DOCS / "wording.js").read_bytes()).hexdigest() == checked


def test_the_page_cannot_send_anything() -> None:
    page = (DOCS / "index.html").read_text()
    assert "This isn't the IRS." in page
    policy = re.search(r'Content-Security-Policy" content="([^"]*)"', page)
    assert policy
    allowed = dict(rule.split(" ", 1) for rule in policy[1].split("; "))
    assert allowed.pop("default-src") == "'none'", "so nothing that isn't named below is allowed"
    assert allowed == {
        "script-src": "'self'",
        "style-src": "'self'",
        "img-src": "data:",
        "base-uri": "'none'",
        "form-action": "'none'",
    }
    assert re.findall(r'<script src="([^"]*)"></script>', page) == list(SCRIPTS)
    assert page.count("<script") == len(SCRIPTS)
    code = "".join((DOCS / name).read_text() for name in SCRIPTS)
    assert not re.search(
        r"innerHTML|insertAdjacent|document\.write|eval\(|fetch\(|localStorage", code
    )
    outside = re.findall(r"https?://[^\s\"'`),]+", page + code)
    assert outside
    ours = (
        "https://www.irs.gov/",
        "https://apps.irs.gov/app/eos/",
        "https://github.com/nave462000/filed-in-time",
    )
    assert all(link.startswith(ours) for link in outside)


if __name__ == "__main__":
    TABLE.write_text(due_dates())
