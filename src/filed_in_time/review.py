"""A small web page, on this computer only, where the owner reads drafts and decides.

Nothing can be sent from here. Other websites can't reach it or press its buttons: it answers only
to this computer, only under its own name, and every change needs a token from its own pages.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import errno
import hmac
import re
import secrets
import time
import traceback
import urllib.parse
from collections.abc import Callable, Iterable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import ClassVar, NamedTuple, cast

from filed_in_time import answers, messages, replies, review_pages, sending, trial
from filed_in_time.messages import Message, Sender
from filed_in_time.review_pages import Html, draft_path
from filed_in_time.store import (
    ANSWER,
    ApprovalError,
    Draft,
    Finding,
    HandCheck,
    Kind,
    SavedReply,
    Store,
    open_store,
)

_HOST = "127.0.0.1"
_MAX_FORM_BYTES = 200_000

_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; form-action 'self'; "
    "frame-ancestors 'none'; base-uri 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}


class PortError(Exception):
    """The page can't open, because something else is in the way."""


class _RefusedError(Exception):
    def __init__(self, status: HTTPStatus, text: str) -> None:
        super().__init__(text)
        self.status = status


class _Redirect(NamedTuple):
    path: str


def _local_today() -> dt.date:
    return dt.datetime.now(tz=dt.UTC).astimezone().date()


_TIMES = "check-times.txt"
"""One number for each check. It isn't in the database, because nothing depends on it."""


def _no_files(store: Store) -> None:
    return None


def make_server(
    data_dir: Path,
    port: int,
    newest: Callable[[Store], dt.date | None] = _no_files,
    today: Callable[[], dt.date] = _local_today,
) -> ThreadingHTTPServer:
    """Set up the page. `port` 0 picks any free one.

    `newest` gives the date of the IRS files here. It's asked each time, because new ones can be
    downloaded while the page is open.
    """
    token = secrets.token_urlsafe(32)

    class Handler(_Handler):
        _data_dir = data_dir
        _token = token
        _newest = staticmethod(newest)
        _today = staticmethod(today)
        _opened: ClassVar[dict[str, float]] = {}

    try:
        return ThreadingHTTPServer((_HOST, port), Handler)
    except OSError as error:
        if error.errno != errno.EADDRINUSE:
            raise
        raise PortError(
            f"something else is using port {port} on this computer, probably this page in another "
            f"window. Stop it there with Ctrl-C, or add --port {port + 1}"
        ) from None


def _same_contact(finding: Finding, others: Iterable[Finding]) -> list[Finding]:
    """The other groups that would be written to at the same address."""

    def contact(of: Finding) -> str:
        return messages.same_address((of.answer["contact"] or {"value": ""})["value"])

    return [f for f in others if f is not finding and contact(f) and contact(f) == contact(finding)]


class _Handler(BaseHTTPRequestHandler):
    _data_dir: Path
    _token: str
    _newest: Callable[[Store], dt.date | None]
    _today: Callable[[], dt.date]
    _opened: ClassVar[dict[str, float]]
    """When each contact's page was opened last. It times the checks, and says who was left."""

    def do_GET(self) -> None:
        self._answer(self._get)

    def do_POST(self) -> None:
        self._answer(self._post)

    def log_message(self, *args: object) -> None:
        """Keep no log. The addresses alone show which organizations are being looked at."""

    def _answer(self, handle: Callable[[Store], Html | _Redirect]) -> None:
        try:
            self._check_host()
            if self.path == "/style.css":
                css = resources.files("filed_in_time").joinpath("review.css").read_bytes()
                self._send(HTTPStatus.OK, css, "text/css; charset=utf-8")
                return
            with open_store(self._data_dir) as store:
                result = handle(store)
        except _RefusedError as refused:
            body = review_pages.error(refused.status.phrase, str(refused))
            self._send_page(refused.status, refused.status.phrase, body)
        except ApprovalError as error:
            body = review_pages.error("Not approved", str(error))
            self._send_page(HTTPStatus.CONFLICT, "Not approved", body)
        except Exception as error:
            # Whoever pressed a button has to know that it didn't work.
            traceback.print_exc()
            title = "Something went wrong"
            body = review_pages.error(title, f"This may not have been saved. {error!r}")
            self._send_page(HTTPStatus.INTERNAL_SERVER_ERROR, title, body)
        else:
            if isinstance(result, _Redirect):
                self._send(HTTPStatus.SEE_OTHER, b"", "text/plain", location=result.path)
            else:
                self._send(HTTPStatus.OK, result.encode("utf-8"), "text/html; charset=utf-8")

    def _check_host(self) -> None:
        """Refuse requests under any other name, so another site can't point its own name here."""
        port = cast(ThreadingHTTPServer, self.server).server_port
        if self.headers.get("Host") not in (f"{_HOST}:{port}", f"localhost:{port}"):
            raise _RefusedError(HTTPStatus.FORBIDDEN, "This page answers only on this computer.")

    # Pages

    def _get(self, store: Store) -> Html | _Redirect:
        address = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(address.path)
        done = urllib.parse.parse_qs(address.query).get("done", [""])[0]
        notice = {
            "approved": "Approved. Changing a word or the address would cancel it.",
            "rejected": "Rejected.",
            "saved": "Saved.",
            "next": "Saved. Here's the next one.",
            "stopped": "Recorded. We won't write to them again.",
        }.get(done, "")
        if path == "/":
            pairs = [(draft, store.decision(draft)) for draft in store.drafts()]
            sent = {send.draft_key: send for send in store.sends() if send.state != "refused"}
            sender = messages.load_sender(self._data_dir)
            body = review_pages.draft_list(pairs, sent, sender, self._token)
            return review_pages.page("Drafts", body, "Drafts", notice)
        if path == "/replies":
            names = {draft.key: draft.organization for draft in store.drafts()}
            body = review_pages.reply_list(store.replies(), names, self._token)
            return review_pages.page("Replies", body, "Replies", notice)
        if match := re.fullmatch(r"/replies/(\d{1,9})", path):
            reply = store.reply(int(match[1]))
            if reply:
                return self._reply(store, reply, notice)
        if path == "/research":
            left_out = self._left_out(store)
            findings = store.findings()
            body = review_pages.finding_list(
                findings, left_out, trial.FEWEST, self._times(), self._opened
            )
            return review_pages.page("Research", body, "Research", notice)
        if match := re.fullmatch(r"/drafts/([\w:]+)(/edit)?", path):
            draft = store.draft(match[1])
            if draft and match[2]:
                body = review_pages.draft_edit(draft, self._token)
                return review_pages.page(f"Edit {draft.organization}", body, "Drafts")
            if draft:
                return self._draft(store, draft, notice)
        if match := re.fullmatch(r"/research/(\d{9})", path):
            by_ein = {finding.target.ein: finding for finding in store.findings()}
            if finding := by_ein.get(match[1]):
                self._opened[match[1]] = time.monotonic()
                if done == "next":
                    notice = f"{notice} {review_pages.pace(self._times())}"
                body = review_pages.finding_detail(
                    finding,
                    self._left_out(store).get(finding.organization_key, ""),
                    [f.target.name.title() for f in _same_contact(finding, by_ein.values())],
                    self._token,
                )
                return review_pages.page("Research", body, "Research", notice)
        raise _RefusedError(HTTPStatus.NOT_FOUND, "There's nothing at this address.")

    def _reply(self, store: Store, reply: SavedReply, notice: str) -> Html:
        first = store.draft(reply.organization)
        answer = store.draft(f"{ANSWER}{reply.organization}:{reply.id}")
        ours = replies.texts_sent(store, reply.organization)
        written_to = {send.organization for send in store.sends() if send.state != "refused"}
        names = {key: draft.organization for key in written_to if (draft := store.draft(key))}
        body = review_pages.reply_detail(reply, ours, first, answer, names, self._token)
        return review_pages.page("Reply", body, "Replies", notice)

    def _draft(self, store: Store, draft: Draft, notice: str) -> Html:
        answers_to = None
        if draft.is_answer and (reply := store.reply(draft.reply_number)):
            ours = replies.texts_sent(store, draft.organization_key)
            answers_to = review_pages.reply_card(reply, ours)
        body = review_pages.draft_detail(
            draft,
            store.decision(draft),
            store.sent(draft.key),
            self._reasons(store, draft),
            answers_to,
            self._token,
        )
        return review_pages.page(draft.organization, body, "Drafts", notice)

    def _left_out(self, store: Store) -> dict[str, str]:
        """Who public lists leave out, and why, going by the newest files here."""
        self._newest(store)
        return store.left_out()

    def _reasons(self, store: Store, draft: Draft) -> list[str]:
        sender = messages.load_sender(self._data_dir)
        return sending.reasons_to_wait(draft, store, self._today(), self._newest(store), sender)

    def _times(self) -> list[int]:
        """How many seconds each contact took to check. A damaged file must not stop the page."""
        with contextlib.suppress(OSError):
            lines = (self._data_dir / _TIMES).read_text("ascii", errors="replace").splitlines()
            return [int(line) for line in lines if re.fullmatch("[0-9]{1,6}", line)]
        return []

    def _keep_time(self, seconds: float) -> None:
        with contextlib.suppress(OSError), (self._data_dir / _TIMES).open("a") as file:
            file.write(f"{seconds:.0f}\n")

    # Changes

    def _post(self, store: Store) -> Html | _Redirect:
        form = self._form()
        path = urllib.parse.unquote(self.path)
        if path == "/sender":
            sender = Sender(form["name"].strip(), " ".join(form["postal_address"].split()))
            messages.save_sender(self._data_dir, sender)
            store.sign(sender)
            return _Redirect("/?done=saved")
        if match := re.fullmatch(r"/research/(\d{9})", path):
            again = any(f.target.ein == match[1] and f.hand_check for f in store.findings())
            check = HandCheck(
                form["same_group"],
                form["usable"],
                form.get("note", "").strip(),
                dt.datetime.now(tz=dt.UTC).date(),
                left_out=form["trouble"] != "no",
            )
            store.save_hand_check(match[1], check)
            put_off = sorted(self._opened.keys() - {match[1]}, key=self._opened.__getitem__)
            if again:  # They came back to correct it, so the one they saw last is still next.
                put_off = put_off[:-1]
            elif opened := self._opened.get(match[1]):
                self._keep_time(time.monotonic() - opened)
            left_out = self._left_out(store)
            following = review_pages.next_to_check(
                store.findings(), left_out, after=match[1], put_off=put_off
            )
            if following:
                return _Redirect(f"/research/{following.target.ein}?done=next")
            return _Redirect("/research?done=saved")
        if path == "/replies/aside":
            return self._set_aside(store, form)
        if match := re.fullmatch(r"/replies/(\d{1,9})(/place)?", path):
            reply = store.reply(int(match[1]))
            if reply is None:
                raise _RefusedError(HTTPStatus.NOT_FOUND, "There's nothing at this address.")
            settle = self._place_reply if match[2] else self._settle_reply
            return settle(store, reply, form)
        match = re.fullmatch(r"/drafts/([\w:]+)/(approve|reject|edit|sent|settle|heard)", path)
        draft = store.draft(match[1]) if match else None
        if match is None or draft is None:
            raise _RefusedError(HTTPStatus.NOT_FOUND, "There's nothing at this address.")
        if match[2] == "sent":
            if not sending.record_by_hand(store, draft):
                text = "This exact message isn't approved, or it's on record already."
                raise _RefusedError(HTTPStatus.CONFLICT, text)
            return _Redirect(f"{draft_path(draft)}?done=saved")
        if match[2] == "settle":
            sending.settle_unknown(store, draft, went_out=form["went_out"] == "yes")
            return _Redirect(f"{draft_path(draft)}?done=saved")
        if match[2] == "heard":
            stop = form["stop"] == "yes"
            replies.heard_another_way(store, draft, stop, form.get("note", "").strip())
            return _Redirect("/replies?done=" + ("stopped" if stop else "saved"))
        if match[2] == "approve":
            if missing := review_pages.what_to_look_for(draft) - form.keys():
                raise _RefusedError(HTTPStatus.BAD_REQUEST, review_pages.LOOK_FIRST[min(missing)])
            store.approve(draft.key, form["fingerprint"])
            return _Redirect("/?done=approved")
        if match[2] == "reject":
            store.reject(draft.key, ": ".join(filter(None, [form["reason"], form.get("note", "")])))
            return _Redirect("/?done=rejected")
        if form["fingerprint"] != draft.fingerprint:
            raise ApprovalError("This draft has changed since you opened it. Please edit it again.")
        body = form["body"].replace("\r\n", "\n").strip() + "\n"
        store.edit(draft.key, form["address"].strip(), Message(form["subject"].strip(), body))
        return _Redirect(f"{draft_path(draft)}?done=saved")

    def _set_aside(self, store: Store, form: dict[str, str]) -> _Redirect:
        """The ticked emails aren't about anyone we wrote to."""
        numbers = [int(key[6:]) for key in form if re.fullmatch(r"reply_\d{1,9}", key)]
        ticked = [reply for number in numbers if (reply := store.reply(number))]
        unmatched = [reply for reply in ticked if not reply.organization]
        if not unmatched:
            raise _RefusedError(HTTPStatus.BAD_REQUEST, "Tick the ones to set aside first.")
        for reply in unmatched:
            replies.place(store, reply, "")
        return _Redirect("/replies?done=saved")

    def _place_reply(self, store: Store, reply: SavedReply, form: dict[str, str]) -> _Redirect:
        """Say who an email is about, if the program couldn't tell or got it wrong."""
        organization = form["organization"]
        if organization == review_pages.NOBODY:
            replies.place(store, reply, "")
            return _Redirect("/replies?done=saved")
        if not any(send.organization == organization for send in store.sends()):
            raise _RefusedError(HTTPStatus.BAD_REQUEST, "Choose an organization we've written to.")
        replies.place(store, reply, organization)
        return _Redirect(f"/replies/{reply.id}?done=saved")

    def _settle_reply(self, store: Store, reply: SavedReply, form: dict[str, str]) -> _Redirect:
        if form["kind"] not in list(Kind):
            raise _RefusedError(HTTPStatus.BAD_REQUEST, "There's no such kind of reply.")
        kind = Kind(form["kind"])
        wants_answer = form["then"] == "answer"
        texts = [key for key in answers.TEXTS if wants_answer and f"text_{key}" in form]
        own_words = wants_answer and "needs_own_words" in form
        if wants_answer and not (texts or own_words):
            raise _RefusedError(HTTPStatus.BAD_REQUEST, "Choose at least one text for the answer.")
        if wants_answer and not (reply.from_address and reply.organization):
            raise _RefusedError(HTTPStatus.BAD_REQUEST, "There's nobody to answer.")
        sender = messages.load_sender(self._data_dir)
        draft = replies.settle(store, reply, kind, texts, own_words, sender)
        if draft:
            return _Redirect(draft_path(draft))
        store.finish_reply(reply.id)
        return _Redirect("/replies?done=" + ("stopped" if kind is Kind.STOP else "saved"))

    def _form(self) -> dict[str, str]:
        """The submitted form, if it really came from one of this page's own forms."""
        length = int(self.headers.get("Content-Length") or 0)
        if length > _MAX_FORM_BYTES:
            raise _RefusedError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "That's too much text.")
        text = self.rfile.read(length).decode("utf-8")
        form = _Form(urllib.parse.parse_qsl(text))
        if not hmac.compare_digest(form.get("token", "").encode(), self._token.encode()):
            raise _RefusedError(
                HTTPStatus.FORBIDDEN,
                "This form is from an earlier run of the page. Go back, reload and try again.",
            )
        return form

    # Replies

    def _send_page(self, status: HTTPStatus, title: str, body: Html) -> None:
        content = review_pages.page(title, body).encode("utf-8")
        self._send(status, content, "text/html; charset=utf-8")

    def _send(self, status: HTTPStatus, body: bytes, kind: str, location: str = "") -> None:
        self.send_response(status)
        for name, value in _HEADERS.items():
            self.send_header(name, value)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        if location:
            self.send_header("Location", location)
        self.end_headers()
        self.wfile.write(body)


class _Form(dict[str, str]):
    def __missing__(self, key: str) -> str:
        raise _RefusedError(HTTPStatus.BAD_REQUEST, f"The form is missing its {key}.")
