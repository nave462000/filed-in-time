"""The HTML of the review page. Every value is escaped, because much of it comes from the web."""

from __future__ import annotations

import datetime as dt
import html
import urllib.parse
from collections.abc import Iterable, Sequence

from filed_in_time import messages, survey
from filed_in_time.messages import Sender
from filed_in_time.pages import PageCheck
from filed_in_time.store import Decision, Draft, Evidence, Finding

REJECT_REASONS = ("Wrong group", "Wrong contact", "Closed or not active", "Something else")


class Html(str):
    """Text that's already safe to put in a page."""

    __slots__ = ()


def fill(template: str, **values: object) -> Html:
    """Put values into a template, escaping everything that isn't already HTML."""
    safe = {k: v if isinstance(v, Html) else html.escape(str(v)) for k, v in values.items()}
    return Html(template.format_map(safe))


def join(parts: Iterable[Html]) -> Html:
    return Html("".join(parts))


def page(title: str, body: Html, current: str = "", notice: str = "") -> Html:
    def tab(name: str, path: str) -> Html:
        here = Html(' aria-current="page"') if name == current else Html("")
        return fill('<a href="{path}"{here}>{name}</a>', path=path, name=name, here=here)

    return fill(
        """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · Filed in Time</title>
<link rel="stylesheet" href="/style.css">
</head>
<body>
<header><strong>Filed in Time</strong><nav>{tabs}</nav>
<span class="quiet">Private. Nothing is sent from here.</span></header>
<main>{notice}{body}</main>
</body>
</html>
""",
        title=title,
        tabs=join([tab("Drafts", "/"), tab("Research", "/research")]),
        notice=fill('<p class="notice" role="status">{text}</p>', text=notice)
        if notice
        else Html(""),
        body=body,
    )


def _token(token: str) -> Html:
    return fill('<input type="hidden" name="token" value="{token}">', token=token)


# The list of drafts


def draft_list(drafts: Sequence[tuple[Draft, Decision | None]], sender: Sender, token: str) -> Html:
    waiting = [pair for pair in drafts if pair[1] is None]
    decided = [pair for pair in drafts if pair[1] is not None]
    approved = sum(decision.verdict == "approved" for _, decision in decided if decision)
    return fill(
        """<h1>Drafts</h1>
<p>{waiting} waiting, {approved} approved, {rejected} rejected. Soonest deadline first.</p>
{sender}{waiting_table}{decided_table}""",
        waiting=len(waiting),
        approved=approved,
        rejected=len(decided) - approved,
        sender=_sender_form(token) if sender == messages.UNKNOWN_SENDER else Html(""),
        waiting_table=_draft_table("Waiting for you", waiting),
        decided_table=_draft_table("Decided", decided),
    )


def _sender_form(token: str) -> Html:
    return fill(
        """<form class="card" method="post" action="/sender">{token}
<h2>Who are these from?</h2>
<p>Every message ends with a real name and postal address, so people can check who's writing.
Nothing can be approved without them. They're kept only on this computer.</p>
<label>Name <input name="name" required autocomplete="name"></label>
<label>Postal address <input name="postal_address" required autocomplete="street-address"></label>
<button>Add to every draft</button>
</form>""",
        token=_token(token),
    )


def _draft_table(title: str, drafts: Sequence[tuple[Draft, Decision | None]]) -> Html:
    if not drafts:
        return Html("")
    rows = join(
        fill(
            """<tr><td><a href="{path}">{organization}</a></td><td>{recipient}</td>
<td class="date">{due}</td><td>{status}</td></tr>""",
            path=draft_path(draft),
            organization=draft.organization,
            recipient=draft.recipient,
            due=_date(draft.due),
            status=_status(draft, decision),
        )
        for draft, decision in drafts
    )
    return fill(
        """<h2>{title}</h2><div class="scroll"><table>
<thead><tr><th>Organization</th><th>For</th><th>First deadline</th><th>Status</th></tr></thead>
<tbody>{rows}</tbody></table></div>""",
        title=title,
        rows=rows,
    )


def _status(draft: Draft, decision: Decision | None) -> Html:
    if decision:
        kind = "good" if decision.verdict == "approved" else "bad"
        return _pill(decision.verdict.capitalize(), kind)
    if draft.problems():
        return _pill("Not ready", "warn")
    return _pill("Waiting", "plain")


def _pill(text: str, kind: str) -> Html:
    return fill('<span class="pill {kind}">{text}</span>', kind=kind, text=text)


def draft_path(draft: Draft) -> str:
    return "/drafts/" + urllib.parse.quote(draft.key, safe=":")


# One draft beside its evidence


def draft_detail(draft: Draft, decision: Decision | None, token: str) -> Html:
    return fill(
        """<p><a href="/">All drafts</a></p>
<h1>{organization} {status}</h1>
<div class="columns">
<section aria-label="Message">
<dl><dt>To</dt><dd>{recipient}<br><span class="address">{address}</span> <span class="quiet">by
{channel}</span></dd><dt>Subject</dt><dd>{subject}</dd></dl>
{problems}<pre class="message">{body}</pre>
{actions}
</section>
<section aria-label="Evidence"><h2>Evidence</h2>{evidence}
<p class="quiet">IRS files as of {as_of}. First deadline {due}.</p></section>
</div>""",
        organization=draft.organization,
        status=_status(draft, decision),
        recipient=draft.recipient,
        address=draft.address,
        channel=draft.channel,
        subject=draft.message.subject,
        body=draft.message.body,
        problems=_problems(draft) if decision is None else Html(""),
        actions=_actions(draft, decision, token),
        evidence=_evidence(draft.evidence),
        as_of=_date(draft.as_of),
        due=_date(draft.due),
    )


def _problems(draft: Draft) -> Html:
    problems = draft.problems()
    if not problems:
        return Html("")
    return fill(
        """<div class="card warn"><h2>Not ready to approve</h2><ul>{problems}</ul>
<a class="button" href="{path}/edit">Edit</a></div>""",
        problems=join(fill("<li>{text}</li>", text=text) for text in problems),
        path=draft_path(draft),
    )


def _actions(draft: Draft, decision: Decision | None, token: str) -> Html:
    path = draft_path(draft)
    edit = fill('<a class="button" href="{path}/edit">Edit</a>', path=path)
    if decision and decision.verdict == "approved":
        said = f"You approved this exact message on {_date(decision.decided_at)}."
        approve = Html("")
    elif decision:
        said = f"You rejected this on {_date(decision.decided_at)}: {decision.reason}"
        approve = Html("")
    elif draft.problems():
        return _reject_form(path, token)
    else:
        said = ""
        approve = fill(
            """<form method="post" action="{path}/approve">{token}
<input type="hidden" name="fingerprint" value="{fingerprint}">
<button class="go">Approve this exact message to {address}</button></form>""",
            path=path,
            token=_token(token),
            fingerprint=draft.fingerprint,
            address=draft.address,
        )
    return fill(
        '{said}<div class="actions">{approve}{edit}</div>{reject}',
        said=fill("<p>{said}</p>", said=said) if said else Html(""),
        approve=approve,
        edit=edit,
        reject=Html("")
        if decision and decision.verdict == "rejected"
        else _reject_form(path, token),
    )


def _reject_form(path: str, token: str) -> Html:
    choices = join(
        fill(
            '<label class="choice"><input type="radio" name="reason" value="{reason}" required> '
            "{reason}</label>",
            reason=reason,
        )
        for reason in REJECT_REASONS
    )
    return fill(
        """<details><summary>Reject</summary><form method="post" action="{path}/reject">{token}
<fieldset><legend>Why?</legend>{choices}</fieldset>
<label>Note, if you like <input name="note"></label>
<button>Reject</button></form></details>""",
        path=path,
        token=_token(token),
        choices=choices,
    )


def draft_edit(draft: Draft, token: str) -> Html:
    return fill(
        """<p><a href="{path}">Back without saving</a></p>
<h1>Edit: {organization}</h1>
<p>Saving a change cancels any approval, because approval covers one exact text and address.</p>
<form method="post" action="{path}/edit">{token}
<label>Address ({channel}) <input name="address" value="{address}" required></label>
<label>Subject <input name="subject" value="{subject}" required></label>
<label>Message <textarea name="body" rows="32" required>
{body}</textarea></label>
<button class="go">Save</button></form>""",
        path=draft_path(draft),
        organization=draft.organization,
        channel=draft.channel,
        address=draft.address,
        subject=draft.message.subject,
        body=draft.message.body,
        token=_token(token),
    )


def _evidence(items: Sequence[Evidence]) -> Html:
    if not items:
        return Html("<p>None recorded.</p>")
    return join(
        fill(
            """<article class="card"><h3>{claim}</h3>{quote}
<p>{dated}{link} <span class="quiet">opened {checked}</span> {check}</p></article>""",
            claim=item.claim,
            quote=fill("<blockquote>{quote}</blockquote>", quote=item.quote)
            if item.quote
            else Html(""),
            dated=fill("Dated {date}. ", date=item.dated) if item.dated else Html(""),
            link=_link(item.source_url),
            checked=_date(item.checked_on),
            check=_page_check(item.page_check),
        )
        for item in items
    )


def _page_check(result: str) -> Html:
    kinds = {PageCheck.MISSING: "bad", PageCheck.UNREADABLE: "warn"}
    return _pill(result.capitalize(), kinds.get(PageCheck(result), "good")) if result else Html("")


def _link(url: str) -> Html:
    """A link to a source. Only web addresses are clickable, whatever a page or model supplied."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return fill("<span>{url}</span>", url=url)
    return fill(
        '<a href="{url}" target="_blank" rel="noopener noreferrer">{host}</a>',
        url=url,
        host=parts.hostname or url,
    )


# Research results, for checking by hand


def finding_list(findings: Sequence[Finding]) -> Html:
    checked = sum(finding.hand_check is not None for finding in findings)
    if not findings:
        return Html(
            "<h1>Research</h1><p>No results yet. docs/research.md explains how to run it.</p>"
        )
    rows = join(
        fill(
            """<tr><td><a href="/research/{ein}">{name}</a></td><td>{town}</td><td>{result}</td>
<td>{checked}</td></tr>""",
            ein=finding.target.ein,
            name=messages.tidy_name(finding.target.name),
            town=finding.target.city.title(),
            result=_result(finding),
            checked=_pill("Checked", "good") if finding.hand_check else Html(""),
        )
        for finding in findings
    )
    return fill(
        """<h1>Research</h1>
<p>{checked} of {total} checked by hand. The groups are in the random order they were drawn in, so
the first 30 are a fair sample.</p>
<div class="scroll"><table><thead><tr><th>Group</th><th>Town</th><th>Contact</th><th>By hand</th>
</tr></thead><tbody>{rows}</tbody></table></div>""",
        checked=checked,
        total=len(findings),
        rows=rows,
    )


def _result(finding: Finding) -> Html:
    contact = finding.answer["contact"]
    if not contact:
        return _pill("Not found", "plain")
    kind = "good" if survey.is_usable(finding.answer) else "warn"
    return _pill(f"{contact['kind'].capitalize()}, {contact['confidence']} confidence", kind)


def finding_detail(finding: Finding, token: str) -> Html:
    target, answer = finding.target, finding.answer
    contact = answer["contact"]
    reached = (
        fill(
            '<p><span class="address">{value}</span><br>{kind}, reaches {reaches}. '
            "{confidence} confidence. {check}</p>",
            value=contact["value"],
            kind=contact["kind"].capitalize(),
            reaches=contact["reaches"],
            confidence=contact["confidence"].capitalize(),
            check=_page_check(finding.page_checks["contact"] or ""),
        )
        if contact
        else Html("<p>No contact found.</p>")
    )
    return fill(
        """<p><a href="/research">All results</a></p>
<h1>{name}</h1>
<div class="columns">
<section aria-label="Result">
<dl><dt>On file</dt><dd>{town}, {state}. EIN {ein}</dd>
<dt>Same group?</dt><dd>{same}</dd><dt>Active?</dt><dd>{activity}</dd>
<dt>Contact</dt><dd>{reached}</dd><dt>Summary</dt><dd>{summary}</dd></dl>
{form}</section>
<section aria-label="Evidence"><h2>Evidence</h2>{evidence}</section>
</div>""",
        name=messages.tidy_name(target.name),
        town=target.city.title(),
        state=target.state,
        ein=f"{target.ein[:2]}-{target.ein[2:]}",
        same=answer["same_group"].capitalize(),
        activity=answer["activity"].capitalize(),
        reached=reached,
        summary=answer["summary"],
        form=_check_form(finding, token),
        evidence=_evidence(finding.evidence()),
    )


def _check_form(finding: Finding, token: str) -> Html:
    check = finding.hand_check

    def choices(name: str, chosen: str) -> Html:
        return join(
            fill(
                '<label class="choice"><input type="radio" name="{name}" value="{value}" '
                "required{checked}> {label}</label>",
                name=name,
                value=value,
                label=value.capitalize(),
                checked=Html(" checked") if value == chosen else Html(""),
            )
            for value in ("yes", "no", "unsure")
        )

    return fill(
        """<form class="card" method="post" action="/research/{ein}">{token}
<h2>Your check</h2><p>Open each source and read it yourself.</p>
<fieldset><legend>Do the sources show this same group?</legend>{same}</fieldset>
<fieldset><legend>Would this contact reach someone who runs it today?</legend>{usable}</fieldset>
<label>Note, if you like <input name="note" value="{note}"></label>
<button class="go">Save</button></form>""",
        ein=finding.target.ein,
        token=_token(token),
        same=choices("same_group", check.same_group if check else ""),
        usable=choices("usable", check.usable if check else ""),
        note=check.note if check else "",
    )


def error(title: str, text: str) -> Html:
    return fill(
        '<h1>{title}</h1><p>{text}</p><p><a href="/">All drafts</a></p>', title=title, text=text
    )


def _date(day: dt.date) -> str:
    return f"{day:%b} {day.day}, {day.year}"
