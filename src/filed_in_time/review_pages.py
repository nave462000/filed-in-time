"""The HTML of the review page. Every value is escaped, because much of it comes from the web."""

from __future__ import annotations

import datetime as dt
import html
import statistics
import textwrap
import urllib.parse
from collections.abc import Container, Iterable, Mapping, Sequence

from filed_in_time import answers, messages, survey
from filed_in_time.messages import Sender
from filed_in_time.pages import PageCheck
from filed_in_time.replies import new_text
from filed_in_time.sending import is_in_progress
from filed_in_time.store import (
    Decision,
    Draft,
    Evidence,
    Finding,
    Kind,
    SavedReply,
    Sent,
    Source,
)

NOBODY = "nobody"
"""What the form says when an email isn't about anyone we wrote to."""

REJECT_REASONS = (
    "Wrong group",
    "Wrong contact",
    "Closed or not active",
    "Accused of wrongdoing",
    "Something else",
)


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
        tabs=join([tab("Drafts", "/"), tab("Replies", "/replies"), tab("Research", "/research")]),
        notice=fill('<p class="notice" role="status">{text}</p>', text=notice)
        if notice
        else Html(""),
        body=body,
    )


def _token(token: str) -> Html:
    return fill('<input type="hidden" name="token" value="{token}">', token=token)


# The list of drafts


def draft_list(
    drafts: Sequence[tuple[Draft, Decision | None]],
    sent: Mapping[str, Sent],
    sender: Sender,
    token: str,
) -> Html:
    gone = [pair for pair in drafts if pair[0].key in sent]
    left = [pair for pair in drafts if pair[0].key not in sent]
    waiting = [pair for pair in left if pair[1] is None]
    approved = [pair for pair in left if pair[1] and pair[1].verdict == "approved"]
    rejected = [pair for pair in left if pair[1] and pair[1].verdict == "rejected"]
    return fill(
        """<h1>Drafts</h1>
<p>{waiting} waiting, {approved} approved, {sent} sent, {rejected} rejected. Soonest deadline
first.</p>
{sender}{tables}""",
        waiting=len(waiting),
        approved=len(approved),
        sent=len(gone),
        rejected=len(rejected),
        sender=_sender_form(token) if sender == messages.UNKNOWN_SENDER else Html(""),
        tables=join(
            _draft_table(title, pairs, sent)
            for title, pairs in (
                ("Waiting for you", waiting),
                ("Approved", approved),
                ("Sent", gone),
                ("Rejected", rejected),
            )
        ),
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


def _draft_table(
    title: str, drafts: Sequence[tuple[Draft, Decision | None]], sent: Mapping[str, Sent]
) -> Html:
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
            status=_status(draft, decision, sent.get(draft.key)),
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


def _status(draft: Draft, decision: Decision | None, sent: Sent | None) -> Html:
    if sent:
        if sent.state == "started":
            return _pill("Did it go out?", "warn")
        return _pill(f"Sent {_date(sent.day)}", "good")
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


def draft_detail(
    draft: Draft,
    decision: Decision | None,
    sent: Sent | None,
    reasons: Sequence[str],
    answers_to: Html | None,
    token: str,
) -> Html:
    """`reasons` are why it can't go out yet. `answers_to` shows the reply that an answer is for."""
    if sent:
        actions = _after_sending(draft, sent, token)
    else:
        ready = decision is not None and decision.verdict == "approved"
        next_step = _next_step(draft, reasons, token) if ready else Html("")
        actions = join([next_step, _actions(draft, decision, token)])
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
<section aria-label="Evidence">{evidence}
<p class="quiet">IRS files as of {as_of}. First deadline {due}.</p></section>
</div>""",
        organization=draft.organization,
        status=_status(draft, decision, sent),
        recipient=draft.recipient,
        address=draft.address,
        channel=draft.channel,
        subject=draft.message.subject,
        body=draft.message.body,
        problems=_problems(draft) if decision is None else Html(""),
        actions=actions,
        evidence=answers_to or join([Html("<h2>Evidence</h2>"), _evidence(draft.evidence)]),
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
<input type="hidden" name="fingerprint" value="{fingerprint}">{looked}
<button class="go">Approve this exact message to {address}</button></form>""",
            path=path,
            token=_token(token),
            fingerprint=draft.fingerprint,
            looked=_have_you_looked(draft),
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


LOOK_FIRST = {
    "looked": "Search for charges and lawsuits first, and tick the box.",
    "unfiled": "Look for a newer return first, and tick the box.",
}
"""What to say if the owner approves without having looked. The names are those of the boxes."""


def what_to_look_for(draft: Draft) -> set[str]:
    """What the owner has to look for before approving it.

    For a single group, they looked for trouble when they confirmed its contact.
    """
    if draft.is_answer or not draft.organization_key.startswith("parent:"):
        return set()
    return {"looked", "unfiled"} if messages.is_about_the_office(draft.message) else {"looked"}


def _have_you_looked(draft: Draft) -> Html:
    boxes = what_to_look_for(draft)
    trouble = fill(
        """<p>First search {search} for charges, lawsuits, fraud or a government action.</p>
<label class="choice"><input type="checkbox" name="looked" value="yes" required> I looked, and found
nothing that should stop this</label>""",
        search=_search_for_trouble(draft.organization),
    )
    newer = Html(
        """<p>A long return can take months to show up in the files this comes from. So look up each
EIN in this email in <a href="https://apps.irs.gov/app/eos/" target="_blank"
rel="noopener noreferrer">the IRS's search</a>, and see if the organization shows a newer return on
its own website.</p>
<label class="choice"><input type="checkbox" name="unfiled" value="yes" required> I looked, and
found no return for a later year than the one in this email</label>"""
    )
    return join(html for name, html in (("looked", trouble), ("unfiled", newer)) if name in boxes)


def _next_step(draft: Draft, reasons: Sequence[str], token: str) -> Html:
    if reasons:
        return fill(
            """<div class="card warn"><h2>Approved, but it can't go out</h2>
<ul>{reasons}</ul></div>""",
            reasons=join(fill("<li>{text}</li>", text=text) for text in reasons),
        )
    record = fill(
        """<form method="post" action="{path}/sent">{token}
<button>I've sent this myself</button></form>""",
        path=draft_path(draft),
        token=_token(token),
    )
    if draft.channel == "web form":
        return fill(
            """<div class="card"><h2>Ready for you to send</h2>
<p>Open {form}, paste in the message above, and send it. Then come back and record it here.</p>
{record}</div>""",
            form=_link(draft.address),
            record=record,
        )
    return fill(
        """<div class="card"><h2>Ready to go out</h2>
<p><code>filed-in-time send</code> lists everything that's ready. If you'd rather send this one from
your own mail program, record it here afterwards.</p>{record}</div>""",
        record=record,
    )


def _after_sending(draft: Draft, sent: Sent, token: str) -> Html:
    path = draft_path(draft)
    day = _date(sent.day)
    if is_in_progress(sent):
        return Html(
            """<div class="card"><h2>On its way, or cut off a moment ago</h2>
<p>Look again in ten minutes. If nobody knows by then whether it went out, this page will ask
you.</p></div>"""
        )
    if sent.state == "started":
        return fill(
            """<form class="card warn" method="post" action="{path}/settle">{token}
<h2>Did this go out?</h2>
<p>Something went wrong while it was being sent on {day}. Look for it in your Sent folder, but some
providers don't keep a copy there. If you can't tell, say yes. A message that's missed does less
harm than one that comes twice.</p>
<div class="actions"><button name="went_out" value="yes">Yes, it went out</button>
<button name="went_out" value="no">No, it didn't</button></div></form>""",
            path=path,
            token=_token(token),
            day=day,
        )
    return fill(
        """<p>{who} on {day}.</p>
<details><summary>They got in touch another way</summary>
<form method="post" action="{path}/heard">{token}
<p>Replies by email are found on their own. Record a call or anything else here, because either
answer ends our outreach to them.</p>
<label>Note, if you like <input name="note"></label>
<div class="actions"><button name="stop" value="no">They answered</button>
<button name="stop" value="yes">They asked us to stop</button></div></form></details>""",
        who="Sent" if sent.method == "email" else "You sent this",
        day=day,
        path=path,
        token=_token(token),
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
        """<details class="reject"><summary>Reject</summary>
<form method="post" action="{path}/reject">{token}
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
<input type="hidden" name="fingerprint" value="{fingerprint}">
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
        fingerprint=draft.fingerprint,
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
            link=_link(item.source_url, item.quote),
            checked=_date(item.checked_on),
            check=_page_check(item.page_check),
        )
        for item in items
    )


def _page_check(result: str) -> Html:
    kinds = {PageCheck.MISSING: "bad", PageCheck.UNREADABLE: "warn"}
    return _pill(result.capitalize(), kinds.get(PageCheck(result), "good")) if result else Html("")


def _link(url: str, quote: str = "") -> Html:
    """A link to a source. Only web addresses are clickable, whatever a page or model supplied.

    With a quote, the browser goes straight to those words on the page and marks them.
    """
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:  # Such as "http://[garden".
        return fill("<span>{url}</span>", url=url)
    if parts.scheme not in ("http", "https"):
        return fill("<span>{url}</span>", url=url)
    words = quote.split()
    if words and not parts.fragment:
        ends = [words] if len(words) < 10 else [words[:4], words[-4:]]
        marks = (urllib.parse.quote(" ".join(end), safe="").replace("-", "%2D") for end in ends)
        url = f"{url.removesuffix('#')}#:~:text={','.join(marks)}"
    return fill(
        '<a href="{url}" target="_blank" rel="noopener noreferrer">{host}</a>',
        url=url,
        host=parts.hostname or url,
    )


# Replies


def reply_list(replies: Sequence[SavedReply], names: Mapping[str, str], token: str) -> Html:
    if not replies:
        return Html("<h1>Replies</h1><p>None yet. docs/sending.md explains how to fetch them.</p>")
    unmatched = [reply for reply in replies if not reply.done and not reply.organization]
    waiting = [reply for reply in replies if not reply.done and reply.organization]
    return fill(
        "<h1>Replies</h1><p>{waiting} to read, {done} dealt with. Newest first.</p>{tables}",
        waiting=len(waiting) + len(unmatched),
        done=len(replies) - len(waiting) - len(unmatched),
        tables=join(
            [
                _unmatched(unmatched, token),
                _reply_table("To read", waiting, names),
                _reply_table("Dealt with", [reply for reply in replies if reply.done], names),
            ]
        ),
    )


def _unmatched(replies: Sequence[SavedReply], token: str) -> Html:
    """The emails that hold everything back, with a quick way to clear those that needn't."""
    if not replies:
        return Html("")
    rows = join(
        fill(
            """<tr><td><input type="checkbox" name="reply_{number}"
aria-label="Set aside {address}"></td>
<td><a href="/replies/{number}">{address}</a></td><td>{kind}</td>
<td>{subject}<br><span class="quiet">{start}</span></td><td class="date">{received}</td></tr>""",
            number=reply.id,
            address=reply.from_address or "Sender not known",
            kind=_kind(reply.kind),
            subject=reply.subject or "(No subject)",
            start=textwrap.shorten(reply.body, 120, placeholder=" ..."),
            received=_date(reply.received_at),
        )
        for reply in replies
    )
    return fill(
        """<form class="card warn" method="post" action="/replies/aside">{token}
<h2>Nothing goes out until you've looked at these</h2>
<p>The program can't tell who they're about. Open any that could be from someone we wrote to. Tick
the others, such as ads.</p>
<div class="scroll"><table class="replies unmatched">
<thead><tr><th><span class="hidden">Set aside</span></th><th>From</th><th>What it is</th>
<th>In short</th><th>Received</th></tr></thead><tbody>{rows}</tbody></table></div>
<button>Set aside the ones I ticked</button></form>""",
        token=_token(token),
        rows=rows,
    )


def _reply_table(title: str, replies: Sequence[SavedReply], names: Mapping[str, str]) -> Html:
    if not replies:
        return Html("")
    rows = join(
        fill(
            """<tr><td><a href="/replies/{number}">{organization}</a></td><td>{kind}</td>
<td>{summary}</td><td class="date">{received}</td></tr>""",
            number=reply.id,
            organization=names.get(reply.organization, reply.organization) or "Nobody we wrote to",
            kind=_kind(reply.kind),
            summary=reply.summary or reply.subject,
            received=_date(reply.received_at),
        )
        for reply in replies
    )
    return fill(
        """<h2>{title}</h2><div class="scroll"><table class="replies">
<thead><tr><th>Organization</th><th>What it is</th><th>In short</th><th>Received</th></tr></thead>
<tbody>{rows}</tbody></table></div>""",
        title=title,
        rows=rows,
    )


def _kind(kind: Kind) -> Html:
    colors = {
        Kind.UNSORTED: "warn",
        Kind.QUESTION: "warn",
        Kind.DOUBTS: "warn",
        Kind.STOP: "bad",
        Kind.UPSET: "bad",
        Kind.BOUNCED: "bad",
        Kind.WILL_FILE: "good",
        Kind.FILED: "good",
    }
    return _pill(kind.capitalize(), colors.get(kind, "plain"))


def _is_from_a_person(reply: SavedReply) -> bool:
    """Whether there may be someone at the other end to answer."""
    return reply.from_address != "" and reply.kind is not Kind.BOUNCED


def _sender(reply: SavedReply) -> str:
    if reply.failed_address:
        return f"Mail to {reply.failed_address}"
    return reply.from_address or ("Not by email" if reply.is_by_hand else "Sender not known")


def reply_card(reply: SavedReply, ours: Sequence[str]) -> Html:
    """What someone wrote, without the copy of our own message, which is folded away below."""
    said = new_text(reply.body, ours)
    return fill(
        """<h2>What they wrote</h2>
<p>{kind} <span class="address">{address}</span> <span class="quiet">{received}</span></p>
{summary}<pre class="message">{said}</pre>
<details><summary>The whole email</summary><pre class="message">{body}</pre></details>""",
        kind=_kind(reply.kind),
        address=_sender(reply),
        received=_date(reply.received_at),
        summary=fill("<p>In short: {text}</p>", text=reply.summary) if reply.summary else Html(""),
        said=said or "(Nothing besides our own message. Check the whole email to be sure.)",
        body=reply.body,
    )


def reply_detail(
    reply: SavedReply,
    ours: Sequence[str],
    first: Draft | None,
    answer: Draft | None,
    names: Mapping[str, str],
    token: str,
) -> Html:
    """`ours` is what we wrote to them. `names` are all the organizations it could be about."""
    links = [(first, "Our message to them"), (answer, "Our answer")]
    who = _who_form(reply, names, token)
    if reply.organization or reply.done:
        forms = [
            _settle_form(reply, token, first is not None and _is_from_a_person(reply)),
            fill("<details><summary>It's about someone else</summary>{who}</details>", who=who),
        ]
    else:
        forms = [
            fill(
                """<div class="card warn"><h2>Who is this about?</h2>
<p>The program can't tell. It could be a request to stop, so nothing else goes out until you've
said.</p>{who}</div>""",
                who=who,
            )
        ]
    return fill(
        """<p><a href="/replies">All replies</a></p>
<h1>{organization}</h1>
<div class="columns"><section aria-label="Reply">{card}</section>
<section aria-label="What to do">{forms}{links}</section></div>""",
        organization=first.organization if first else reply.subject or "An email",
        card=reply_card(reply, ours),
        forms=join(forms),
        links=join(
            fill('<p><a href="{path}">{label}</a></p>', path=draft_path(draft), label=label)
            for draft, label in links
            if draft
        ),
    )


def _who_form(reply: SavedReply, names: Mapping[str, str], token: str) -> Html:
    options = join(
        fill('<option value="{key}">{name}</option>', key=key, name=name)
        for key, name in sorted(names.items(), key=lambda pair: pair[1])
        if key != reply.organization
    )
    return fill(
        """<form method="post" action="/replies/{number}/place">{token}
<label>Organization <select name="organization" required>
<option value="" disabled selected>Choose one</option>{options}
<option value="{nobody}">Nobody we wrote to</option></select></label>
<button>Save</button></form>""",
        number=reply.id,
        token=_token(token),
        options=options,
        nobody=NOBODY,
    )


_EFFECTS = {
    Kind.STOP: "We've stopped writing to them because of this. If it isn't really a request to "
    "stop, such as a line at the end about some mailing list, say what it is instead.",
    Kind.UPSET: "We've stopped writing to them because of this, but you can still answer.",
    Kind.BOUNCED: "Nothing else goes to that address because of this. If it works after all, "
    'choose "Automatic reply".',
}


def _settle_form(reply: SavedReply, token: str, can_answer: bool) -> Html:
    kinds = join(
        fill(
            '<label class="choice"><input type="radio" name="kind" value="{kind}" required'
            "{checked}> {label}</label>",
            kind=kind,
            label=kind.capitalize(),
            checked=Html(" checked") if kind is reply.kind else Html(""),
        )
        for kind in Kind
        if kind is not Kind.UNSORTED and (kind is not Kind.BOUNCED or reply.kind is kind)
    )
    texts = join(
        fill(
            '<label class="choice"><input type="checkbox" name="text_{key}"> {when}</label>',
            key=key,
            when=text.when,
        )
        for key, text in answers.TEXTS.items()
    )
    answer = fill(
        """<details><summary>Write an answer</summary>
<fieldset><legend>Reviewed texts to put in it</legend>{texts}
<label class="choice"><input type="checkbox" name="needs_own_words"> Something else, in my own
words</label></fieldset>
<button name="then" value="answer" class="go">Draft it, for me to approve</button></details>""",
        texts=texts,
    )
    effect = _EFFECTS.get(reply.kind)
    return fill(
        """<form class="card" method="post" action="/replies/{number}">{token}
<h2>What to do</h2>{effect}
<fieldset><legend>What is it?</legend>{kinds}</fieldset>{answer}
<div class="actions"><button name="then" value="done">No answer needed</button></div></form>""",
        number=reply.id,
        token=_token(token),
        effect=fill("<p>{text}</p>", text=effect) if effect else Html(""),
        kinds=kinds,
        answer=answer if can_answer else Html(""),
    )


# Research results, for checking by hand


def next_to_check(
    findings: Sequence[Finding],
    left_out: Container[str],
    after: str = "",
    put_off: Container[str] = (),
) -> Finding | None:
    """The next result with a contact that nobody has checked, starting over at the end.

    The first ten come up in the list's random order, so that they say something about the rest.
    After those, the ones with high confidence come first, because they're the quickest to check.
    Phone numbers come last. Those in `put_off` were opened before and left, so they can wait.
    """
    eins = [finding.target.ein for finding in findings]
    start = eins.index(after) + 1 if after in eins else 0
    waiting = [
        finding
        for finding in (*findings[start:], *findings[:start])
        if finding.hand_check is None
        and survey.is_usable(finding.answer)
        and finding.organization_key not in left_out
    ]
    if sum(finding.hand_check is not None for finding in findings) >= FAIR_START:
        waiting.sort(
            key=lambda finding: (
                not survey.can_be_written_to(finding.answer),
                finding.answer["contact"]["confidence"] != "high",
            )
        )
    waiting.sort(key=lambda finding: finding.target.ein in put_off)
    return waiting[0] if waiting else None


FAIR_START = 10


def pace(times: Sequence[int]) -> str:
    """How long a check takes the owner, from the seconds each took, once there are ten to go by.

    It's the one in the middle, because an average would count every coffee break.
    """
    if len(times) < FAIR_START:
        return ""
    typical = statistics.median(times)
    return (
        f"A typical check takes you {_duration(typical)}, "
        f"so 50 more would take about {_duration(50 * typical)}."
    )


def _duration(seconds: float) -> str:
    """Such as "1 minute 50 seconds" or "2 hours 10 minutes", with the smaller one in tens."""
    names = ("minute", "second")
    if seconds >= 3600:
        names, seconds = ("hour", "minute"), seconds / 60
    counts = divmod(max(10, round(seconds / 10) * 10), 60)
    return " ".join(
        f"{count} {name}{'' if count == 1 else 's'}"
        for count, name in zip(counts, names, strict=True)
        if count
    )


def finding_list(
    findings: Sequence[Finding],
    left_out: Container[str],
    needed: int,
    times: Sequence[int],
    put_off: Container[str],
) -> Html:
    checked = sum(finding.hand_check is not None for finding in findings)
    if not findings:
        return Html(
            "<h1>Research</h1><p>No results yet. docs/research.md explains how to run it.</p>"
        )
    following = next_to_check(findings, left_out, put_off=put_off)
    rows = join(
        fill(
            """<tr><td><a href="/research/{ein}">{name}</a></td><td>{town}</td><td>{result}</td>
<td>{checked}</td></tr>""",
            ein=finding.target.ein,
            name=messages.tidy_name(finding.target.name),
            town=finding.target.city.title(),
            result=_result(finding),
            checked=_pill("Left out", "warn")
            if finding.organization_key in left_out
            else _hand_check(finding),
        )
        for finding in findings
    )
    return fill(
        """<h1>Research</h1>
<p>{checked} of {total} checked by hand. {good} of those contacts hold up, and
<a href="{plan}" target="_blank" rel="noopener noreferrer">the test</a> needs at least {needed}.
The list is in a random order, so its first 30 are a fair sample. {pace}</p>
{button}
<div class="scroll"><table><thead><tr><th>Group</th><th>Town</th><th>Contact</th><th>By hand</th>
</tr></thead><tbody>{rows}</tbody></table></div>""",
        checked=checked,
        total=len(findings),
        good=sum(f.holds_up and f.organization_key not in left_out for f in findings),
        plan=f"{messages.PROJECT_URL}/blob/main/docs/test-plan.md",
        needed=needed,
        pace=pace(times),
        button=fill(
            '<p><a class="button go" href="/research/{ein}">Check the next one</a></p>'
            "<p>This takes the first ten from the list, and after that those with high confidence "
            "first.</p>",
            ein=following.target.ein,
        )
        if following
        else Html(""),
        rows=rows,
    )


def _hand_check(finding: Finding) -> Html:
    if finding.hand_check is None:
        return Html("")
    return _pill("Left out", "warn") if finding.hand_check.left_out else _pill("Checked", "good")


def _result(finding: Finding) -> Html:
    contact = finding.answer["contact"]
    if not contact:
        return _pill("Not found", "plain")
    kind = "good" if survey.is_usable(finding.answer) else "warn"
    return _pill(f"{contact['kind'].capitalize()}, {contact['confidence']} confidence", kind)


def finding_detail(finding: Finding, left_out: str, shared: Sequence[str], token: str) -> Html:
    """One result. `left_out` says why nobody may write to the group, if nobody may, and `shared`
    which other groups have the same contact."""
    target, answer = finding.target, finding.answer
    contact = answer["contact"]
    reached = (
        fill(
            '<p><span class="address">{value}</span> {check}<br>{kind}, reaches {reaches}. '
            "{confidence} confidence.</p>{others}",
            value=contact["value"],
            kind=contact["kind"].capitalize(),
            reaches=contact["reaches"],
            confidence=contact["confidence"].capitalize(),
            check=_page_check(finding.page_checks["contact"] or ""),
            others=fill("<p>Also the contact for {names}.</p>", names=", ".join(shared))
            if shared
            else Html(""),
        )
        if contact
        else Html("<p>No contact found.</p>")
    )
    return fill(
        """<p><a href="/research">All results</a></p>
<h1>{name}</h1>
{warning}
<dl><dt>On file</dt><dd>{town}, {state}. EIN {ein}</dd>
<dt>Same group?</dt><dd>{same}</dd><dt>Active?</dt><dd>{activity}</dd>
<dt>Summary</dt><dd>{summary}</dd></dl>
{form}""",
        name=messages.tidy_name(target.name),
        warning=fill(
            '<p class="notice">This group is left out, because {why}. It won\'t hear from us, '
            "whatever you answer here.</p>",
            why=left_out,
        )
        if left_out
        else Html(""),
        town=target.city.title(),
        state=target.state,
        ein=f"{target.ein[:2]}-{target.ein[2:]}",
        same=answer["same_group"].capitalize(),
        activity=answer["activity"].capitalize(),
        summary=answer["summary"],
        form=_check_form(finding, reached, token),
    )


def _search_for_trouble(name: str, place: str = "") -> Html:
    """Links that search for news that a group, or someone who runs it, is accused of something."""
    words = "(lawsuit OR charged OR indicted OR fraud OR sanctions OR investigation)"
    return fill(
        """<a href="{web}" target="_blank" rel="noopener noreferrer">the web</a> and
<a href="{justice}" target="_blank" rel="noopener noreferrer">the Justice Department's site</a>""",
        web=_search(f'"{name}" {place} {words}'),
        justice=_search(f'site:justice.gov "{name}"'),
    )


def _search(query: str) -> str:
    return f"https://duckduckgo.com/?{urllib.parse.urlencode({'q': query})}"


def _check_form(finding: Finding, reached: Html, token: str) -> Html:
    """Three questions, each with what it asks about right under it. `reached` is the contact."""
    check = finding.hand_check
    evidence = finding.evidence()
    about_the_group = len(finding.answer["same_group_evidence"])

    def choices(name: str, chosen: str) -> Html:
        return fill(
            '<div class="choices">{choices}</div>',
            choices=join(
                fill(
                    '<label class="choice"><input type="radio" name="{name}" value="{value}" '
                    "required{checked}> {label}</label>",
                    name=name,
                    value=value,
                    label=value.capitalize(),
                    checked=Html(" checked") if value == chosen else Html(""),
                )
                for value in ("yes", "no", "unsure")
            ),
        )

    return fill(
        """<form class="card" method="post" action="/research/{ein}">{token}
<h2>Your check</h2><p>Open each source and read it yourself.</p>
<fieldset><legend>1. Do the sources show this same group?</legend>{group}{same}</fieldset>
<fieldset><legend>2. Would this contact reach someone who runs it today?</legend>
{reached}{contact}{usable}</fieldset>
<fieldset><legend>3. Are they in trouble with the authorities?</legend>
{said}<p>Search {search} for charges, lawsuits, fraud or a government action.</p>
<label class="choice"><input type="radio" name="trouble" value="no" required{clear}> I looked, and
found nothing</label>
<label class="choice"><input type="radio" name="trouble" value="yes" required{trouble}> Yes, or I'm
not sure. Leave them out</label></fieldset>
<label>Note, if you like <input name="note" value="{note}"></label>
<button class="go">Save</button></form>""",
        ein=finding.target.ein,
        token=_token(token),
        group=_evidence(evidence[:about_the_group]),
        reached=reached,
        contact=_evidence(evidence[about_the_group:]),
        # Claude was told to say so there if it came across any trouble.
        said=fill("<p>Claude's summary: {summary}</p>", summary=finding.answer["summary"])
        if finding.source is Source.CLAUDE
        else Html(""),
        same=choices("same_group", check.same_group if check else ""),
        usable=choices("usable", check.usable if check else ""),
        search=_search_for_trouble(
            finding.answer["name"] or messages.tidy_name(finding.target.name),
            f"{finding.target.city.title()} {finding.target.state}",
        ),
        clear=Html(" checked") if check and not check.left_out else Html(""),
        trouble=Html(" checked") if check and check.left_out else Html(""),
        note=check.note if check else "",
    )


def error(title: str, text: str) -> Html:
    return fill(
        '<h1>{title}</h1><p>{text}</p><p><a href="/">All drafts</a></p>', title=title, text=text
    )


def _date(day: dt.date) -> str:
    return f"{day:%b} {day.day}, {day.year}"
