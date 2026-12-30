"""Use the review page the way a browser does, and the way an attacker would."""

from __future__ import annotations

import datetime as dt
import html
import http.client
import re
import threading
import urllib.parse
from collections.abc import Callable, Iterator, Sequence
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

import pytest
from fake_claude import ANSWER, claim
from test_messages import AS_OF, write_to_office
from test_outreach import FOUND
from test_research import TARGET
from test_sending import NEWEST, ONE, STILL, TODAY
from test_store import DRAFT, bounce_back

from filed_in_time import answers, messages, review, review_pages
from filed_in_time.cli import main
from filed_in_time.messages import UNKNOWN_SENDER
from filed_in_time.pages import PageCheck
from filed_in_time.store import Draft, Evidence, HandCheck, Kind, Sent, open_store


class Reply(NamedTuple):
    status: int
    text: str
    headers: http.client.HTTPMessage


class Browser:
    def __init__(self, server: ThreadingHTTPServer) -> None:
        self.port = server.server_port

    def get(self, path: str, **headers: str) -> Reply:
        return self._send("GET", path, None, headers)

    def post(self, path: str, form: dict[str, str], **headers: str) -> Reply:
        """Submit a form as it is, without the hidden fields."""
        headers = {"Content-Type": "application/x-www-form-urlencoded"} | headers
        return self._send("POST", path, urllib.parse.urlencode(form), headers)

    def submit(self, page: str, action: str, **fields: str) -> Reply:
        """Open a page and submit one of its forms, hidden fields included."""
        text = self.get(page).text
        form = re.search(rf'action="{re.escape(action)}">(.*?)</form>', text, re.DOTALL)
        assert form, f"no such form on {page}"
        hidden = re.findall(r'type="hidden" name="(\w+)" value="([^"]*)"', form[1])
        return self.post(action, dict(hidden) | fields)

    def _send(self, method: str, path: str, body: str | None, headers: dict[str, str]) -> Reply:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        reply = Reply(response.status, response.read().decode(), response.headers)
        connection.close()
        shown = re.search(r"&lt;/?(a|br|d[dt]|div|h\d|li|p|span|t[dr])\b", reply.text)
        assert not shown, "a page shows its own code"
        return reply


@pytest.fixture
def data(tmp_path: Path) -> Path:
    messages.save_sender(tmp_path, messages.Sender("Pat Example", "1 Example Street"))
    with open_store(tmp_path) as store:
        store.save([DRAFT])
    return tmp_path


@pytest.fixture
def browser(data: Path) -> Iterator[Browser]:
    server = review.make_server(data, 0, newest=lambda store: NEWEST, today=lambda: TODAY)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield Browser(server)
    server.shutdown()
    server.server_close()


def approved(data: Path) -> list[Draft]:
    with open_store(data) as store:
        return store.approved()


PAGE = "/drafts/parent:0042"


def test_shows_a_draft_beside_its_evidence(browser: Browser) -> None:
    assert "Chess League" in browser.get("/").text
    text = browser.get(PAGE).text
    assert "2 Chess League clubs could lose" in text
    assert "A claim" in text
    assert "a quote" in text
    assert "Found on the page" in text
    assert "Dated 2026-10" in text
    assert "opened Dec 7, 2026" in text
    assert 'href="https://chess.example#:~:text=a%20quote"' in text


def test_says_so_if_the_page_is_open_in_another_window(data: Path) -> None:
    """Such as the one from before an update."""
    server = review.make_server(data, 0)
    try:
        with pytest.raises(SystemExit) as stopped:
            main(["--data-dir", str(data), "review", "--port", str(server.server_port)])
    finally:
        server.server_close()
    assert f"something else is using port {server.server_port} on this computer" in str(
        stopped.value
    )
    assert f"--port {server.server_port + 1}" in str(stopped.value)


def test_approving_records_it_for_that_exact_text(browser: Browser, data: Path) -> None:
    reply = browser.submit(PAGE, f"{PAGE}/approve", looked="yes")
    assert (reply.status, reply.headers["Location"]) == (303, "/?done=approved")
    assert approved(data) == [DRAFT]
    assert "You approved this exact message" in browser.get(PAGE).text


def test_nobody_approves_a_message_to_a_parent_without_looking_for_trouble(
    browser: Browser, data: Path
) -> None:
    """No list has every charge or lawsuit, so a person has to look."""
    text = html.unescape(browser.get(PAGE).text)
    assert 'href="https://duckduckgo.com/?q=%22Chess+League%22++%28lawsuit+OR+charged' in text
    assert 'href="https://duckduckgo.com/?q=site%3Ajustice.gov+%22Chess+League%22"' in text
    reply = browser.submit(PAGE, f"{PAGE}/approve")
    assert (reply.status, approved(data)) == (400, [])
    assert "Search for charges and lawsuits first" in reply.text


def test_nobody_approves_a_message_about_a_head_office_without_looking_for_a_newer_return(
    browser: Browser, data: Path
) -> None:
    """One of the first six had just filed. Only its own website showed that."""
    with open_store(data) as store:
        store.edit(DRAFT.key, DRAFT.address, write_to_office())
    assert 'href="https://apps.irs.gov/app/eos/"' in browser.get(PAGE).text
    reply = browser.submit(PAGE, f"{PAGE}/approve", looked="yes")
    assert (reply.status, approved(data)) == (400, [])
    assert "Look for a newer return first" in reply.text
    assert browser.submit(PAGE, f"{PAGE}/approve", unfiled="yes").status == 400
    assert browser.submit(PAGE, f"{PAGE}/approve", looked="yes", unfiled="yes").status == 303
    assert len(approved(data)) == 1


def test_for_a_single_group_that_was_part_of_checking_its_contact(
    browser: Browser, data: Path
) -> None:
    where = f"/drafts/group:{TARGET.ein}"
    with open_store(data) as store:
        store.save([DRAFT._replace(key=f"group:{TARGET.ein}")])
    assert 'name="looked"' in browser.get(PAGE).text
    assert 'name="unfiled"' not in browser.get(PAGE).text
    assert 'name="looked"' not in browser.get(where).text
    assert browser.submit(where, f"{where}/approve").status == 303


def test_editing_cancels_an_approval(browser: Browser, data: Path) -> None:
    browser.submit(PAGE, f"{PAGE}/approve", looked="yes")
    body = DRAFT.message.body.replace("Hello", "Dear friends").replace("\n", "\r\n")
    fields = {"address": DRAFT.address, "subject": DRAFT.message.subject, "body": body}
    assert browser.submit(f"{PAGE}/edit", f"{PAGE}/edit", **fields).status == 303
    assert approved(data) == []
    assert "Approve this exact message" in browser.get(PAGE).text
    browser.submit(PAGE, f"{PAGE}/approve", looked="yes")
    assert approved(data)[0].message.body.startswith("Dear friends,\n")


def test_saving_without_a_change_keeps_the_approval(browser: Browser, data: Path) -> None:
    browser.submit(PAGE, f"{PAGE}/approve", looked="yes")
    body = DRAFT.message.body.replace("\n", "\r\n")
    fields = {"address": DRAFT.address, "subject": DRAFT.message.subject, "body": body}
    browser.submit(f"{PAGE}/edit", f"{PAGE}/edit", **fields)
    assert len(approved(data)) == 1


def test_an_old_tab_cannot_approve_text_it_never_showed(browser: Browser, data: Path) -> None:
    stale = browser.get(PAGE).text
    token = re.search(r'name="token" value="([^"]+)"', stale)
    fingerprint = re.search(r'name="fingerprint" value="([^"]+)"', stale)
    assert token
    assert fingerprint
    with open_store(data) as store:
        store.edit(DRAFT.key, "other@chess.example", DRAFT.message)
    form = {"token": token[1], "fingerprint": fingerprint[1], "looked": "yes"}
    reply = browser.post(f"{PAGE}/approve", form)
    assert reply.status == 409
    assert "changed since you opened it" in reply.text
    assert approved(data) == []


def test_an_old_tab_cannot_put_old_text_on_a_new_draft(browser: Browser, data: Path) -> None:
    """The dates in it may have changed since."""
    stale = browser.get(f"{PAGE}/edit").text
    hidden = dict(re.findall(r'type="hidden" name="(\w+)" value="([^"]*)"', stale))
    new = DRAFT._replace(message=DRAFT.message._replace(subject="With other dates"))
    with open_store(data) as store:
        store.save([new], replace=True)
    old = {"address": DRAFT.address, "subject": DRAFT.message.subject, "body": "Old"}
    reply = browser.post(f"{PAGE}/edit", hidden | old)
    assert reply.status == 409
    assert "changed since you opened it" in reply.text
    with open_store(data) as store:
        kept = store.draft(DRAFT.key)
    assert kept
    assert kept.message == new.message


def test_a_draft_with_a_problem_has_no_approve_button(browser: Browser, data: Path) -> None:
    with open_store(data) as store:
        store.edit(DRAFT.key, DRAFT.address, DRAFT.message._replace(body="Hello."))
    text = browser.get(PAGE).text
    assert "Not ready to approve" in text
    assert "how to opt out" in text
    assert "/approve" not in text


def test_rejecting_records_why(browser: Browser, data: Path) -> None:
    browser.submit(PAGE, f"{PAGE}/reject", reason="Wrong contact", note="left in 2024")
    assert approved(data) == []
    assert "Wrong contact: left in 2024" in browser.get(PAGE).text


def test_giving_the_sender_once_completes_every_draft(tmp_path: Path) -> None:
    unsigned = DRAFT.message.body.replace("Pat Example", UNKNOWN_SENDER.name).replace(
        "1 Example Street, Springfield", UNKNOWN_SENDER.postal_address
    )
    with open_store(tmp_path) as store:
        store.save([DRAFT._replace(message=DRAFT.message._replace(body=unsigned))])
    server = review.make_server(tmp_path, port=0)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    browser = Browser(server)
    assert "Not ready" in browser.get("/").text
    browser.submit("/", "/sender", name="Pat O'Example", postal_address="1 Example Street")
    assert "Not ready" not in browser.get("/").text
    assert messages.load_sender(tmp_path) == ("Pat O'Example", "1 Example Street")
    server.shutdown()
    server.server_close()


def test_text_from_the_web_cannot_become_part_of_the_page(browser: Browser, data: Path) -> None:
    nasty = Evidence("<script>alert(1)</script>", "javascript:alert(1)", AS_OF, '"><img src=x>')
    with open_store(data) as store:
        store.save([DRAFT._replace(key="parent:0043", organization="<b>Bold", evidence=(nasty,))])
    text = browser.get("/").text + browser.get("/drafts/parent:0043").text
    assert "<script" not in text
    assert "<b>" not in text
    assert "<img" not in text
    assert 'href="javascript' not in text


# What another website, open in the same browser, could try


def test_another_site_cannot_press_the_buttons(browser: Browser, data: Path) -> None:
    form = {"fingerprint": DRAFT.fingerprint}
    assert browser.post(f"{PAGE}/approve", form).status == 403
    assert browser.post(f"{PAGE}/approve", {**form, "token": "guess"}).status == 403
    assert approved(data) == []


def test_another_name_for_this_computer_gets_nothing(browser: Browser) -> None:
    reply = browser.get(PAGE, Host="evil.example")
    assert reply.status == 403
    assert "Chess League" not in reply.text


def test_every_reply_is_locked_down(browser: Browser) -> None:
    for path in ("/", PAGE, "/nothing", "/style.css"):
        headers = browser.get(path).headers
        assert "default-src 'none'" in headers["Content-Security-Policy"]
        assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
        assert headers["Cache-Control"] == "no-store"
        assert headers["Referrer-Policy"] == "no-referrer"


def test_listens_only_on_this_computer(data: Path) -> None:
    server = review.make_server(data, port=0)
    assert server.server_address[0] == "127.0.0.1"
    server.server_close()


@pytest.mark.parametrize("path", ["/drafts/parent:9999", "/research/000000009", "/etc/passwd"])
def test_unknown_addresses(browser: Browser, path: str) -> None:
    assert browser.get(path).status == 404


def test_checking_research_by_hand(browser: Browser, data: Path) -> None:
    with open_store(data) as store:
        store.save_sample([TARGET])
        store.save_finding(TARGET, ANSWER, FOUND.page_checks)
        opened = store.findings()[0].found_on
    assert (
        f"opened {opened:%b} {opened.day}, {opened.year}" in browser.get("/research/000000001").text
    )
    assert "0 of 1 checked by hand" in browser.get("/research").text
    text = browser.get("/research/000000001").text
    assert "hello@garden.example" in text
    assert "Not found on the page" in text
    where = "/research/000000001"
    browser.submit(where, where, same_group="yes", usable="no", note="Old address", trouble="no")
    assert "1 of 1 checked by hand" in browser.get("/research").text
    with open_store(data) as store:
        check = store.findings()[0].hand_check
    assert check
    assert (check.same_group, check.usable, check.note) == ("yes", "no", "Old address")


def test_a_group_can_be_left_out_by_hand(data: Path, browser: Browser) -> None:
    where = f"/research/{TARGET.ein}"
    with open_store(data) as store:
        store.save_sample([TARGET])
        store.save_finding(TARGET, ANSWER, FOUND.page_checks)
    text = html.unescape(browser.get(where).text)
    assert trouble(text) == [("no", ""), ("yes", "")], "it suggests no answer"
    search = "https://duckduckgo.com/?q=%22Example+Garden+Club%22+Oakland+CA+%28lawsuit+OR+charged"
    assert f'href="{search}' in text
    assert "q=site%3Ajustice.gov+%22Example+Garden+Club%22" in text
    assert browser.submit(where, where, same_group="yes", usable="yes").status == 400
    with open_store(data) as store:
        assert store.findings()[0].hand_check is None, "it asks for an answer about trouble"
    browser.submit(where, where, same_group="yes", usable="yes", trouble="yes")
    assert "Left out" in browser.get("/research").text
    assert trouble(browser.get(where).text) == [("no", ""), ("yes", " checked")]
    with open_store(data) as store:
        assert not store.holds_up(TARGET.ein)
        assert not store.findings()[0].holds_up
    browser.submit(where, where, same_group="yes", usable="yes", trouble="no")
    with open_store(data) as store:
        assert store.holds_up(TARGET.ein), "the owner can change their mind"
    assert trouble(browser.get(where).text) == [("no", " checked"), ("yes", "")]


def trouble(page: str) -> list[tuple[str, str]]:
    """The answers about trouble that a page offers. The browser insists on one."""
    return re.findall(r'name="trouble" value="(\w+)" required( checked)?', page)


def test_a_group_that_an_authority_has_acted_against_is_left_out(
    data: Path, browser: Browser
) -> None:
    """Even if its contact was confirmed before."""
    groups = [TARGET._replace(ein=f"00000000{n}") for n in range(1, 4)]
    with open_store(data) as store:
        for position, group in enumerate(groups):
            store.save_site(group, position, "a contact to check", ANSWER, FOUND.page_checks)
        store.save_hand_check(groups[0].ein, HandCheck("yes", "yes", "", TODAY))
        store.save_screening({"group:000000001": "it was <stopped>", "group:000000002": "x"}, TODAY)
    listed = browser.get("/research").text
    assert listed.count("Left out") == 2
    assert "1 of 3 checked by hand. 0 of those contacts hold up" in listed
    assert 'href="/research/000000003">Check the next one</a>' in listed, "nobody has to check them"
    assert "left out, because it was &lt;stopped&gt;." in browser.get("/research/000000001").text
    assert "left out, because" not in browser.get("/research/000000003").text


def test_says_when_a_contact_belongs_to_several_groups(data: Path, browser: Browser) -> None:
    """They'd get a message about each of them."""
    capitals = {**ANSWER, "contact": {**ANSWER["contact"], "value": "Hello@Garden.example"}}
    other = {**ANSWER, "contact": {**ANSWER["contact"], "value": "pat@garden.example"}}
    with open_store(data) as store:
        for n, answer in enumerate((ANSWER, capitals, other), 1):
            group = TARGET._replace(ein=f"00000000{n}", name=f"CLUB {n}")
            store.save_site(group, n, "a contact to check", answer, FOUND.page_checks)
    assert "Also the contact for Club 2." in browser.get("/research/000000001").text
    assert "Also the contact for Club 1." in browser.get("/research/000000002").text
    assert "Also the contact for" not in browser.get("/research/000000003").text


def test_goes_from_one_contact_to_the_next(data: Path, browser: Browser) -> None:
    """With hundreds of them to check, going back to the list each time would add up."""
    groups = [TARGET._replace(ein=f"00000000{n}") for n in range(1, 5)]
    with open_store(data) as store:
        store.save_sample(groups[:2])
        store.save_finding(groups[0], ANSWER, FOUND.page_checks)
        store.save_finding(groups[1], {**ANSWER, "contact": None}, FOUND.page_checks)
        for position, group in enumerate(groups[2:], 1):
            store.save_site(group, position, "a contact to check", ANSWER, FOUND.page_checks)
    listed = browser.get("/research").text
    assert 'href="/research/000000001">Check the next one</a>' in listed

    def check(number: int) -> str:
        where = f"/research/00000000{number}"
        reply = browser.submit(where, where, same_group="yes", usable="yes", trouble="no")
        return str(reply.headers["Location"])

    assert check(3) == "/research/000000004?done=next"
    assert check(4) == "/research/000000001?done=next", "back to the one that was skipped"
    assert check(1) == "/research?done=saved", "the one without a contact can wait"
    listed = browser.get("/research").text
    assert "3 of 4 checked by hand. 3 of those contacts hold up" in listed
    assert "Check the next one" not in listed


def save_contacts(data: Path, levels: Sequence[str]) -> None:
    """One group for each level of confidence, numbered from 1."""
    with open_store(data) as store:
        for number, level in enumerate(levels, 1):
            answer = {**ANSWER, "contact": {**ANSWER["contact"], "confidence": level}}
            group = TARGET._replace(ein=f"{number:09d}")
            store.save_site(group, number, "a contact to check", answer, FOUND.page_checks)


def test_after_a_mixed_first_ten_the_clearest_contacts_come_first(
    data: Path, browser: Browser
) -> None:
    """Checking takes the owner's own time. The first ten show how much, so they can't be easier."""
    save_contacts(data, ("medium", "high") * 7)
    follow = re.search(r'href="(\S+)">Check the next one', browser.get("/research").text)
    order: list[int] = []
    while follow and len(order) < 20:
        where = follow[1]
        order.append(int(where[-9:]))
        reply = browser.submit(where, where, same_group="yes", usable="yes", trouble="no")
        follow = re.match(r"(/research/\d+)\?", str(reply.headers["Location"]))
    assert order == [*range(1, 11), 12, 14, 11, 13], "nobody is skipped"


def test_says_how_long_a_check_takes_after_ten_of_them(
    data: Path, browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    save_contacts(data, ["high"] * 12)
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(review, "time", SimpleNamespace(monotonic=lambda: clock.now))

    def check(number: int, seconds: float) -> str:
        where = f"/research/{number:09d}"
        token = re.search(r'name="token" value="(\S+)"', browser.get(where).text)
        assert token
        clock.now += seconds
        fields = {"token": token[1], "same_group": "yes", "usable": "yes", "trouble": "no"}
        return browser.get(str(browser.post(where, fields).headers["Location"])).text

    said = "A typical check takes you"
    assert said not in check(1, 5000), "a coffee break"
    for number in range(2, 10):
        clock.now += 40000  # The page was still open from the day before. Now it's opened again.
        assert said not in check(number, 110)
    tenth = check(10, 20)
    assert f"{said} 1 minute 50 seconds, so 50 more would take about 1 hour 30 minutes." in tenth
    check(1, 3)
    times = data / "check-times.txt"
    assert times.read_text().split() == ["5000", *["110"] * 8, "20"], "a second look isn't counted"
    assert f"{said} 1 minute 50 seconds" in browser.get("/research").text
    times.write_text("somebody's note\n")
    page = browser.get("/research")
    assert page.status == 200
    assert said not in page.text


@pytest.mark.parametrize(
    "damage",
    [
        lambda path: path.write_text("110\n95\n", "utf-16"),
        lambda path: path.write_text(f"\u00b2\n{'9' * 5000}\n", "utf-8"),
        lambda path: path.mkdir(),
    ],
    ids=["in another encoding", "not numbers", "can't be opened"],
)
def test_a_damaged_file_of_times_never_stops_the_checks(
    data: Path, browser: Browser, damage: Callable[[Path], object]
) -> None:
    save_contacts(data, ["high", "high"])
    damage(data / "check-times.txt")
    assert browser.get("/research").status == 200
    first = "/research/000000001"
    reply = browser.submit(first, first, same_group="yes", usable="yes", trouble="no")
    assert browser.get(str(reply.headers["Location"])).status == 200
    with open_store(data) as store:
        assert store.holds_up("000000001")


def test_answers_are_saved_even_if_nobody_knows_how_long_they_took(
    data: Path, browser: Browser
) -> None:
    """And a double click, which sends the same form again, does no harm."""
    save_contacts(data, ["high", "high"])
    another = "/research/000000002"
    token = re.search(r'name="token" value="(\S+)"', browser.get(another).text)
    assert token
    fields = {"token": token[1], "same_group": "yes", "usable": "yes", "trouble": "no"}
    for _ in range(2):
        reply = browser.post("/research/000000001", fields)
        assert reply.headers["Location"] == f"{another}?done=next"
    with open_store(data) as store:
        assert store.holds_up("000000001")
    assert not (data / "check-times.txt").exists()


@pytest.mark.parametrize(
    ("seconds", "words"),
    [
        (3, "10 seconds"),
        (59, "1 minute"),
        (75, "1 minute 20 seconds"),
        (126, "2 minutes 10 seconds"),
        (3599, "60 minutes"),
        (3600, "1 hour"),
        (5500, "1 hour 30 minutes"),
        (7300, "2 hours"),
    ],
)
def test_rounds_times_to_what_matters(seconds: float, words: str) -> None:
    assert review_pages._duration(seconds) == words


def test_each_question_has_what_it_asks_about_right_under_it(data: Path, browser: Browser) -> None:
    answer = {**ANSWER, "same_group_evidence": [claim("Same name"), claim("Same town")]}
    checks = {"claims": [PageCheck.FOUND] * 4, "contact": PageCheck.FOUND}
    with open_store(data) as store:
        store.save_site(TARGET, 1, "a contact to check", answer, checks)
    page = browser.get(f"/research/{TARGET.ein}").text
    group, contact, authorities = re.findall(r"<fieldset>(.*?)</fieldset>", page, re.DOTALL)

    def asks(question: str) -> tuple[list[str], set[str]]:
        """The evidence under a question, and which answer it takes."""
        shown = re.findall(r"<h3>(.*?)</h3>", question)
        return shown, set(re.findall(r'type="radio" name="(\w+)"', question))

    assert "same group?" in group
    assert asks(group) == (["Same name", "Same town"], {"same_group"})
    assert "reach someone who runs it today?" in contact
    assert asks(contact) == (["Met", "Contact"], {"usable"})
    assert "hello@garden.example</span>" in contact
    assert "<br>Email, reaches the club. High confidence." in contact
    assert "Claude" not in page
    assert "in trouble" in authorities
    assert asks(authorities) == ([], {"trouble"})
    assert page.count("<h3>") == 4, "nothing is shown twice, and nothing is left out"


@pytest.mark.parametrize(
    ("address", "quote"),
    [(PageCheck.FOUND, PageCheck.MISSING), (PageCheck.MISSING, PageCheck.FOUND)],
)
def test_a_contact_and_its_quote_each_keep_their_own_mark(
    data: Path, browser: Browser, address: PageCheck, quote: PageCheck
) -> None:
    """A page can have an address without the words that say whose it is."""
    checks = {"claims": [PageCheck.FOUND, PageCheck.FOUND, quote], "contact": address}
    with open_store(data) as store:
        store.save_site(TARGET, 1, "a contact to check", ANSWER, checks)
    page = browser.get(f"/research/{TARGET.ein}").text
    question = re.findall(r"<fieldset>(.*?)</fieldset>", page, re.DOTALL)[1]
    about_the_address, about_the_quote = question.split("<h3>Contact</h3>")
    marks = re.compile("(?:found|not found) on the page</span>", re.IGNORECASE)
    assert marks.findall(about_the_address)[0].lower() == f"{address}</span>"
    assert [mark.lower() for mark in marks.findall(about_the_quote)] == [f"{quote}</span>"]


def test_shows_what_was_found_even_without_a_contact(data: Path, browser: Browser) -> None:
    answer = {**ANSWER, "contact": None}
    checks = {"claims": [PageCheck.FOUND, PageCheck.MISSING], "contact": None}
    with open_store(data) as store:
        store.save_site(TARGET, 1, "no contact", answer, checks)
    page = browser.get(f"/research/{TARGET.ein}").text
    assert "No contact found." in page
    assert re.findall(r"<h3>(.*?)</h3>", page) == ["Same town", "Met"]
    assert (page.count("Found on the page"), page.count("Not found on the page")) == (1, 1)


def test_what_claude_says_about_trouble_is_where_the_question_is(
    data: Path, browser: Browser
) -> None:
    """Its instructions tell it to put that in the summary."""
    answer = {**ANSWER, "summary": "Its treasurer was <charged> in 2025."}
    with open_store(data) as store:
        store.save_sample([TARGET])
        store.save_finding(TARGET, answer, FOUND.page_checks)
    page = browser.get(f"/research/{TARGET.ein}").text
    authorities = re.findall(r"<fieldset>(.*?)</fieldset>", page, re.DOTALL)[2]
    assert "Claude's summary: Its treasurer was &lt;charged&gt; in 2025." in authorities


def test_an_address_that_makes_no_sense_does_not_break_the_page(
    data: Path, browser: Browser
) -> None:
    answer = {**ANSWER, "activity_evidence": [claim("Met", "https://[garden")]}
    with open_store(data) as store:
        store.save_site(TARGET, 1, "a contact to check", answer, FOUND.page_checks)
    page = browser.get(f"/research/{TARGET.ein}")
    assert page.status == 200
    assert "<span>https://[garden</span>" in page.text


def test_one_that_was_opened_and_left_waits_until_the_end(data: Path, browser: Browser) -> None:
    """Otherwise it would come back after every other one, and be in the way."""
    save_contacts(data, [*["high"] * 11, "medium", "medium"])
    with open_store(data) as store:
        for number in range(1, 11):
            store.save_hand_check(f"{number:09d}", HandCheck("yes", "yes", "", TODAY))

    def offered() -> str:
        found = re.search(r'href="(\S+)">Check the next one', browser.get("/research").text)
        return found[1] if found else ""

    first, second, third = (f"/research/0000000{number}" for number in (11, 12, 13))
    assert offered() == first
    browser.get(first)
    assert offered() == second, "they went back to the list"
    reply = browser.submit(second, second, same_group="yes", usable="yes", trouble="no")
    assert reply.headers["Location"] == f"{third}?done=next"
    reply = browser.submit(third, third, same_group="yes", usable="yes", trouble="no")
    assert reply.headers["Location"] == f"{first}?done=next"


def test_after_a_correction_the_one_they_saw_last_is_still_next(
    data: Path, browser: Browser
) -> None:
    """A double click on Save looks the same from here: it sends the answers twice."""
    save_contacts(data, ["high"] * 4)
    first, left, second = (f"/research/00000000{number}" for number in (1, 2, 3))

    def save() -> str | None:
        reply = browser.submit(first, first, same_group="yes", usable="yes", trouble="no")
        return reply.headers["Location"]

    browser.get(left)
    assert save() == f"{second}?done=next"
    browser.get(second)
    assert save() == f"{second}?done=next"
    browser.get(left)
    assert save() == f"{left}?done=next"


def test_offers_nobody_who_could_not_be_written_to_before_someone_who_could(
    data: Path, browser: Browser
) -> None:
    contact = ANSWER["contact"]
    phone = {**ANSWER, "contact": {**contact, "kind": "phone", "value": "501-555-0100"}}
    doubtful = {**ANSWER, "same_group": "unsure"}
    medium = {**ANSWER, "contact": {**contact, "confidence": "medium"}}
    with open_store(data) as store:
        for number in range(1, 14):
            group = TARGET._replace(ein=f"{number:09d}")
            answer = {11: phone, 12: doubtful, 13: medium}.get(number, ANSWER)
            store.save_site(group, number, "a contact to check", answer, FOUND.page_checks)
            if number <= 10:
                store.save_hand_check(group.ein, HandCheck("yes", "yes", "", TODAY))

    def offered() -> str:
        found = re.search(
            r'href="/research/0*(\d+)">Check the next one', browser.get("/research").text
        )
        return found[1] if found else ""

    assert offered() == "13"
    with open_store(data) as store:
        store.save_hand_check("000000013", HandCheck("yes", "yes", "", TODAY))
    assert offered() == "11"
    with open_store(data) as store:
        store.save_hand_check("000000011", HandCheck("yes", "yes", "", TODAY))
    assert offered() == "", "it isn't clear that number 12 is the same group"


@pytest.mark.parametrize(
    ("url", "quote", "link"),
    [
        ("https://x.example/a", "Plant sale", "https://x.example/a#:~:text=Plant%20sale"),
        ("https://x.example/a", "A - B, C", "https://x.example/a#:~:text=A%20%2D%20B%2C%20C"),
        (
            "https://x.example/a",
            "one two three four five six seven eight nine ten",
            "https://x.example/a#:~:text=one%20two%20three%20four,seven%20eight%20nine%20ten",
        ),
        ("https://x.example/a#top", "Plant sale", "https://x.example/a#top"),
        ("https://x.example/a", "", "https://x.example/a"),
    ],
)
def test_a_source_opens_at_the_quote(url: str, quote: str, link: str) -> None:
    assert f'href="{link}"' in review_pages._link(url, quote)


# After approval


def ready(data: Path, browser: Browser, **changes: object) -> None:
    """Approve a draft that nothing holds back."""
    draft = DRAFT._replace(subjects=(ONE,), **changes)  # type: ignore[arg-type]
    with open_store(data) as store:
        store.save([draft])
        store.save_standings({ONE.ein: STILL})
        store.save_screening({draft.organization_key: ""}, NEWEST)
    browser.submit(PAGE, f"{PAGE}/approve", looked="yes")


def sent(data: Path) -> list[Sent]:
    with open_store(data) as store:
        return store.sends()


def test_says_why_an_approved_draft_has_to_wait(browser: Browser) -> None:
    browser.submit(PAGE, f"{PAGE}/approve", looked="yes")
    text = browser.get(PAGE).text
    assert "Approved, but it can't go out" in text
    assert "record which groups" in text


def test_the_owner_sends_a_web_form_and_records_it(browser: Browser, data: Path) -> None:
    ready(data, browser, channel="web form", address="https://chess.example/contact")
    text = browser.get(PAGE).text
    assert "Ready for you to send" in text
    assert 'href="https://chess.example/contact"' in text
    browser.submit(PAGE, f"{PAGE}/sent")
    (record,) = sent(data)
    assert (record.method, record.state) == ("by hand", "sent")
    text = browser.get(PAGE).text
    assert "You sent this on" in text
    assert f"{PAGE}/edit" not in text
    assert "1 sent" in browser.get("/").text


def test_only_an_approved_message_can_be_recorded_as_sent(browser: Browser, data: Path) -> None:
    ready(data, browser)
    form = re.search(r'name="token" value="([^"]+)"', browser.get(PAGE).text)
    assert form
    browser.submit(PAGE, f"{PAGE}/reject", reason="Wrong contact")
    assert browser.post(f"{PAGE}/sent", {"token": form[1]}).status == 409
    assert sent(data) == []


def test_says_what_a_failed_delivery_means(browser: Browser, data: Path) -> None:
    with open_store(data) as store:
        bounce_back(store, DRAFT.key, DRAFT.address)
    text = browser.get("/replies/1").text
    assert f"Mail to {DRAFT.address}" in text
    assert "Nothing else goes to that address because of this" in text


@pytest.mark.parametrize(
    ("kind", "sender", "can_answer"),
    [
        (Kind.UNSORTED, "robin@x.example", True),
        (Kind.UNSORTED, "", False),
        (Kind.BOUNCED, "mailer-daemon@x.example", False),
    ],
)
def test_offers_an_answer_only_where_someone_could_read_it(
    browser: Browser, data: Path, kind: Kind, sender: str, can_answer: bool
) -> None:
    when = dt.datetime(2027, 1, 6, tzinfo=dt.UTC)
    with open_store(data) as store:
        store.save_reply("<r@x>", DRAFT.key, sender, when, "Hi", "Hi", kind)
    assert ("Write an answer" in browser.get("/replies/1").text) is can_answer


@pytest.mark.usefixtures("clock")
def test_asks_about_a_message_that_was_cut_off(browser: Browser, data: Path) -> None:
    ready(data, browser)
    with open_store(data) as store:
        store.start_send(DRAFT, "<1@x>")
    assert "Did this go out?" in browser.get(PAGE).text
    browser.submit(PAGE, f"{PAGE}/settle", went_out="no")
    assert "Ready to go out" in browser.get(PAGE).text


def test_a_sent_message_can_no_longer_be_edited(browser: Browser, data: Path) -> None:
    ready(data, browser)
    browser.submit(PAGE, f"{PAGE}/sent")
    fields = {"address": "x@chess.example", "subject": "Other", "body": "Other"}
    assert browser.submit(f"{PAGE}/edit", f"{PAGE}/edit", **fields).status == 409
    with open_store(data) as store:
        kept = store.draft(DRAFT.key)
    assert kept
    assert kept.message == DRAFT.message


def test_records_a_phone_call_that_asks_us_to_stop(browser: Browser, data: Path) -> None:
    ready(data, browser)
    browser.submit(PAGE, f"{PAGE}/sent")
    browser.submit(PAGE, f"{PAGE}/heard", stop="yes", note="Robin rang")
    assert "Robin rang" in browser.get("/replies/1").text
    assert "Asked us to stop" in browser.get("/replies").text
    with open_store(data) as store:
        assert store.why_never(DRAFT.key, "")


# Replies


def replied(data: Path, body: str = "What does it cost?", address: str = "robin@x.example") -> None:
    when = dt.datetime(2027, 1, 6, tzinfo=dt.UTC)
    with open_store(data) as store:
        store.save_reply("<r@x>", DRAFT.key, address, when, "Re: hello", body, Kind.UNSORTED)


def test_the_owner_answers_a_reply_from_the_reviewed_texts(browser: Browser, data: Path) -> None:
    replied(data)
    assert "Chess League" in browser.get("/replies").text
    assert "What does it cost?" in browser.get("/replies/1").text
    reply = browser.submit(
        "/replies/1", "/replies/1", kind="has a question", text_cost="on", then="answer"
    )
    where = f"/drafts/answer:{DRAFT.key}:1"
    assert reply.headers["Location"] == where
    text = browser.get(where).text
    assert "What they wrote" in text
    assert "robin@x.example" in text
    assert answers.TEXTS["cost"].text in html.unescape(text)
    assert browser.submit(where, f"{where}/approve").status == 303
    assert "Ready to go out" in browser.get(where).text
    assert "Our answer" in browser.get("/replies/1").text


def test_a_reply_that_needs_no_answer(browser: Browser, data: Path) -> None:
    replied(data, "Thanks, will do")
    browser.submit("/replies/1", "/replies/1", kind="will take care of it", then="done")
    text = browser.get("/replies").text
    assert "0 to read, 1 dealt with" in text
    assert "Will take care of it" in text


@pytest.mark.parametrize(
    ("address", "fields"),
    [
        ("robin@x.example", {"kind": "has a question", "then": "answer"}),
        ("", {"kind": "has a question", "then": "answer", "text_cost": "on"}),
        ("robin@x.example", {"kind": "nonsense", "then": "done"}),
    ],
)
def test_an_answer_needs_a_text_an_address_and_a_known_kind(
    browser: Browser, data: Path, address: str, fields: dict[str, str]
) -> None:
    replied(data, address=address)
    assert browser.submit("/replies/1", "/replies/1", **fields).status == 400


def test_a_reply_cannot_become_part_of_the_page(browser: Browser, data: Path) -> None:
    replied(data, "<script>alert(1)</script><img src=x>", '"><b>x@evil.example')
    for path in ("/replies", "/replies/1"):
        text = browser.get(path).text
        assert "<script" not in text
        assert "<img" not in text
        assert "<b>" not in text


def test_the_owner_says_who_an_unmatched_email_is_about(browser: Browser, data: Path) -> None:
    ready(data, browser)
    browser.submit(PAGE, f"{PAGE}/sent")
    with open_store(data) as store:
        when = dt.datetime(2027, 1, 6, tzinfo=dt.UTC)
        store.save_reply("<s@x>", "", "robin@home.example", when, "Hi", "Stop", Kind.STOP)
        store.save_reply("<n@x>", "", "news@shop.example", when, "Sale", "Buy", Kind.UNSORTED)
    text = browser.get("/replies").text
    assert "Nothing goes out until you" in text
    assert "robin@home.example" in text
    assert '<option value="parent:0042">Chess League</option>' in browser.get("/replies/1").text
    browser.submit("/replies/1", "/replies/1/place", organization="parent:0042")
    assert browser.submit("/replies/2", "/replies/2/place", organization="").status == 400
    browser.submit("/replies/2", "/replies/2/place", organization="nobody")
    with open_store(data) as store:
        assert store.unplaced() == 0
        assert store.why_never("parent:0042", "") == "they asked us to stop"
    bad = browser.post("/replies/2/place", {"token": "x", "organization": "parent:9999"})
    assert bad.status == 403


def test_the_owner_clears_a_pile_of_ads_at_once(browser: Browser, data: Path) -> None:
    ready(data, browser)
    when = dt.datetime(2027, 1, 6, tzinfo=dt.UTC)
    with open_store(data) as store:
        for number in range(3):
            store.save_reply(f"<{number}@x>", "", "ad@x.example", when, "Ad", "Buy", Kind.UNSORTED)
        store.save_reply("<r@x>", DRAFT.key, "robin@x.example", when, "Hi", "Hi", Kind.UNSORTED)
    assert browser.submit("/replies", "/replies/aside").status == 400, "none was ticked"
    browser.submit("/replies", "/replies/aside", reply_1="on", reply_3="on", reply_4="on")
    with open_store(data) as store:
        assert [reply.id for reply in store.replies() if not reply.done] == [4, 2]


def test_a_newsletter_need_not_count_as_a_request_to_stop(browser: Browser, data: Path) -> None:
    when, sender = dt.datetime(2027, 1, 6, tzinfo=dt.UTC), "office@kites.example"
    with open_store(data) as store:
        store.save_reply("<k@x>", "", sender, when, "Kite news", "Fly!\n\nUnsubscribe", Kind.STOP)
    browser.submit("/replies", "/replies/aside", reply_1="on")
    with open_store(data) as store:
        assert store.why_never("", sender) == "they asked us to stop", "to be on the safe side"
    browser.submit("/replies/1", "/replies/1", kind="something else", then="done")
    with open_store(data) as store:
        assert store.why_never("", sender) == "", "so a first message can go there"


def test_a_wrong_choice_can_be_corrected(browser: Browser, data: Path) -> None:
    ready(data, browser)
    browser.submit(PAGE, f"{PAGE}/sent")
    replied(data, "We'd rather you left us alone")
    browser.submit("/replies/1", "/replies/1/place", organization="nobody")
    text = browser.get("/replies/1").text
    assert "Write an answer" not in text, "there's nobody to answer"
    browser.submit("/replies/1", "/replies/1/place", organization=DRAFT.key)
    with open_store(data) as store:
        assert store.has_answered(DRAFT.key)
    browser.submit("/replies/1", "/replies/1", kind="asked us to stop", then="done")
    page = html.unescape(browser.get("/replies/1").text)
    assert "We've stopped writing to them because of this" in page
    browser.submit("/replies/1", "/replies/1", kind="something else", then="done")
    with open_store(data) as store:
        assert store.why_never(DRAFT.key, "") == ""


def test_an_email_can_only_be_about_someone_we_wrote_to(browser: Browser, data: Path) -> None:
    with open_store(data) as store:
        when = dt.datetime(2027, 1, 6, tzinfo=dt.UTC)
        store.save_reply("<s@x>", "", "robin@home.example", when, "Hi", "Hello", Kind.UNSORTED)
    reply = browser.submit("/replies/1", "/replies/1/place", organization="parent:9999")
    assert reply.status == 400


def test_the_page_notices_new_irs_files_while_it_is_open(data: Path) -> None:
    ready_on = iter([NEWEST, None])
    server = review.make_server(data, 0, lambda store: next(ready_on), lambda: TODAY)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    browser = Browser(server)
    assert "No IRS files" not in browser.get(PAGE).text
    with open_store(data) as store:
        store.approve(DRAFT.key, DRAFT.fingerprint)
    assert "No IRS files here" in browser.get(PAGE).text
    server.shutdown()
    server.server_close()


def test_says_so_when_something_unexpected_goes_wrong(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: object) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr("filed_in_time.store.Store.reject", broken)
    reply = browser.submit(PAGE, f"{PAGE}/reject", reason="Wrong contact")
    assert reply.status == 500
    assert "This may not have been saved" in reply.text
    assert "disk full" in reply.text
