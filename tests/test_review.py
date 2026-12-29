"""Use the review page the way a browser does, and the way an attacker would."""

from __future__ import annotations

import http.client
import re
import threading
import urllib.parse
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple

import pytest
from fake_claude import ANSWER
from test_messages import AS_OF
from test_outreach import FOUND
from test_research import TARGET
from test_store import DRAFT

from filed_in_time import messages, review
from filed_in_time.messages import UNKNOWN_SENDER
from filed_in_time.store import Draft, Evidence, open_store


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
        return reply


@pytest.fixture
def data(tmp_path: Path) -> Path:
    messages.save_sender(tmp_path, messages.Sender("Pat Example", "1 Example Street"))
    with open_store(tmp_path) as store:
        store.save([DRAFT])
    return tmp_path


@pytest.fixture
def browser(data: Path) -> Iterator[Browser]:
    server = review.make_server(data, port=0)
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
    assert 'href="https://chess.example"' in text


def test_approving_records_it_for_that_exact_text(browser: Browser, data: Path) -> None:
    reply = browser.submit(PAGE, f"{PAGE}/approve")
    assert (reply.status, reply.headers["Location"]) == (303, "/?done=approved")
    assert approved(data) == [DRAFT]
    assert "You approved this exact message" in browser.get(PAGE).text


def test_editing_cancels_an_approval(browser: Browser, data: Path) -> None:
    browser.submit(PAGE, f"{PAGE}/approve")
    body = DRAFT.message.body.replace("Hello", "Dear friends").replace("\n", "\r\n")
    fields = {"address": DRAFT.address, "subject": DRAFT.message.subject, "body": body}
    assert browser.submit(f"{PAGE}/edit", f"{PAGE}/edit", **fields).status == 303
    assert approved(data) == []
    assert "Approve this exact message" in browser.get(PAGE).text
    browser.submit(PAGE, f"{PAGE}/approve")
    assert approved(data)[0].message.body.startswith("Dear friends,\n")


def test_saving_without_a_change_keeps_the_approval(browser: Browser, data: Path) -> None:
    browser.submit(PAGE, f"{PAGE}/approve")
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
    form = {"token": token[1], "fingerprint": fingerprint[1]}
    reply = browser.post(f"{PAGE}/approve", form)
    assert reply.status == 409
    assert "changed since you opened it" in reply.text
    assert approved(data) == []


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
    browser.submit(where, where, same_group="yes", usable="no", note="Old address")
    assert "1 of 1 checked by hand" in browser.get("/research").text
    with open_store(data) as store:
        check = store.findings()[0].hand_check
    assert check
    assert (check.same_group, check.usable, check.note) == ("yes", "no", "Old address")
