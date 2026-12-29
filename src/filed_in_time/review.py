"""A small web page, on this computer only, where the owner reads drafts and decides.

Nothing can be sent from here. Other websites can't reach it or press its buttons: it answers only
to this computer, only under its own name, and every change needs a token from its own pages.
"""

from __future__ import annotations

import datetime as dt
import hmac
import re
import secrets
import urllib.parse
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import NamedTuple, cast

from filed_in_time import messages, review_pages
from filed_in_time.messages import Message, Sender
from filed_in_time.review_pages import Html, draft_path
from filed_in_time.store import ApprovalError, HandCheck, Store, open_store

_HOST = "127.0.0.1"
_MAX_FORM_BYTES = 200_000

_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; form-action 'self'; "
    "frame-ancestors 'none'; base-uri 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}


class _RefusedError(Exception):
    def __init__(self, status: HTTPStatus, text: str) -> None:
        super().__init__(text)
        self.status = status


class _Redirect(NamedTuple):
    path: str


def make_server(data_dir: Path, port: int) -> ThreadingHTTPServer:
    """Set up the page. `port` 0 picks any free one."""
    token = secrets.token_urlsafe(32)

    class Handler(_Handler):
        _data_dir = data_dir
        _token = token

    return ThreadingHTTPServer((_HOST, port), Handler)


class _Handler(BaseHTTPRequestHandler):
    _data_dir: Path
    _token: str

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
        }.get(done, "")
        if path == "/":
            pairs = [(draft, store.decision(draft)) for draft in store.drafts()]
            sender = messages.load_sender(self._data_dir)
            body = review_pages.draft_list(pairs, sender, self._token)
            return review_pages.page("Drafts", body, "Drafts", notice)
        if path == "/research":
            body = review_pages.finding_list(store.findings())
            return review_pages.page("Research", body, "Research", notice)
        if match := re.fullmatch(r"/drafts/([\w:]+)(/edit)?", path):
            draft = store.draft(match[1])
            if draft and match[2]:
                body = review_pages.draft_edit(draft, self._token)
                return review_pages.page(f"Edit {draft.organization}", body, "Drafts")
            if draft:
                body = review_pages.draft_detail(draft, store.decision(draft), self._token)
                return review_pages.page(draft.organization, body, "Drafts", notice)
        if match := re.fullmatch(r"/research/(\d{9})", path):
            for finding in store.findings():
                if finding.target.ein == match[1]:
                    body = review_pages.finding_detail(finding, self._token)
                    return review_pages.page("Research", body, "Research", notice)
        raise _RefusedError(HTTPStatus.NOT_FOUND, "There's nothing at this address.")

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
            check = HandCheck(
                form["same_group"],
                form["usable"],
                form.get("note", "").strip(),
                dt.datetime.now(tz=dt.UTC).date(),
            )
            store.save_hand_check(match[1], check)
            return _Redirect("/research?done=saved")
        match = re.fullmatch(r"/drafts/([\w:]+)/(approve|reject|edit)", path)
        draft = store.draft(match[1]) if match else None
        if match is None or draft is None:
            raise _RefusedError(HTTPStatus.NOT_FOUND, "There's nothing at this address.")
        if match[2] == "approve":
            store.approve(draft.key, form["fingerprint"])
            return _Redirect("/?done=approved")
        if match[2] == "reject":
            store.reject(draft.key, ": ".join(filter(None, [form["reason"], form.get("note", "")])))
            return _Redirect("/?done=rejected")
        body = form["body"].replace("\r\n", "\n").strip() + "\n"
        store.edit(draft.key, form["address"].strip(), Message(form["subject"].strip(), body))
        return _Redirect(f"{draft_path(draft)}?done=saved")

    def _form(self) -> dict[str, str]:
        """The submitted form, if it really came from one of this page's own forms."""
        length = int(self.headers.get("Content-Length") or 0)
        if length > _MAX_FORM_BYTES:
            raise _RefusedError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "That's too much text.")
        fields = urllib.parse.parse_qsl(self.rfile.read(length).decode("utf-8"))
        form = _Form(fields)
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
