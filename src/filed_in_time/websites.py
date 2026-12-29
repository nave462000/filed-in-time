"""Look for a contact on a group's own website. Plain code: no model, and nothing to pay.

The address is the one the group gave the IRS on its last e-Postcard. Many of those are dead by now,
and some have passed to someone else. So a site counts only if it shows the group's name and where
it is, and has something dated in the last two years. What this finds goes to the Research tab,
where a person checks it against the site before anyone is written to.
"""

from __future__ import annotations

import datetime as dt
import queue
import re
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any, NamedTuple

from filed_in_time import names, pages, survey, visit
from filed_in_time.pages import PageCheck, PageError
from filed_in_time.research import Target
from filed_in_time.store import Source, Store
from filed_in_time.visit import Page, Site, SiteError, host_of, is_walled

_TWO_YEARS = dt.timedelta(days=731)


class Quote(NamedTuple):
    """Some words of a page, exactly as they stand there."""

    url: str
    text: str
    date: str = ""


# Whose site is it?


def names_the_group(target: Target, site: Site) -> tuple[Quote, str] | None:
    """Where the site shows the group's whole name, and how it spells it."""
    article = target.name.split()[0]
    for page in site.pages:
        for line in (page.title, *page.lines):
            if spelled := names.find(target.name, line):
                before, _, _ = line.partition(spelled)
                if article in ("A", "AN", "THE") and before.upper().endswith(f"{article} "):
                    spelled = before[-len(article) - 1 :] + spelled
                return Quote(page.url, _shorten(line, spelled)), spelled
    return None


def is_someone_elses(site: Site) -> Quote | None:
    """Where the site says it isn't the group's.

    Some people take over a lapsed address, keep the name and own up to it in the fine print.
    """
    for page in site.pages:
        for line in page.lines:
            if found := _first(_NOT_THE_GROUP, line):
                return Quote(page.url, _shorten(line, found))
    return None


_NOT_THE_GROUP = re.compile(
    r"\bnot (?:affiliated|associated|connected) with (?:any organi[sz]ation|(?:its|the) former"
    r"|the original)|\bnot the original (?:\w+ )?(?:organi[sz]ation|group|club)",
    re.IGNORECASE,
)


def shows_the_place(target: Target, site: Site, name: str = "") -> tuple[Quote, bool] | None:
    """Where the site mentions the group's tax ID or town, or else its state.

    Best is a mention outside the group's own name, which may have the town in it. The second part
    says whether it's that good: a tax ID or a town, and not just part of the name.
    """
    ein = re.compile(rf"\b{target.ein[:2]}-?{target.ein[2:]}\b")
    state = _STATES.get(target.state, "")
    in_state = re.compile(rf"\b{state}\b|,\s*{target.state}\b") if state else None
    looks: tuple[tuple[Callable[[str], str], bool], ...] = (
        (lambda line: _first(ein, line), True),
        (lambda line: names.find(target.city, line, names.IN_TOWNS), True),
        (lambda line: _first(in_state, line) if in_state else "", False),
    )
    for ignored in dict.fromkeys((name, "")):
        for look, is_precise in looks:
            for page in site.pages:
                for line in (page.title, *page.lines):
                    if found := look(line.replace(ignored, "|") if ignored else line):
                        quote = Quote(page.url, _shorten(line, found))
                        return quote, is_precise and ignored == name
    return None


def shows_another_place(site: Site) -> Quote | None:
    """Where the site mentions a town and its state, such as "Medford, Oregon"."""
    for page in site.pages:
        for line in (page.title, *page.lines):
            if found := _first(_TOWN_AND_STATE, line):
                return Quote(page.url, _shorten(line, found))
    return None


def _first(pattern: re.Pattern[str], line: str) -> str:
    match = pattern.search(line)
    return match.group() if match else ""


_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawai.?i", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
    "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "(?<!West )Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "DC": "(?:Washington,? )?D\\.?C\\b",
    "PR": "Puerto Rico",
}  # fmt: skip
_ANY_STATE = rf"(?:{'|'.join(_STATES)})(?= +\d{{5}}|$|[.,;)])|(?:{'|'.join(_STATES.values())})\b"
_TOWN_AND_STATE = re.compile(rf"[A-Z][a-z]+\.?, (?:{_ANY_STATE})")


def _shorten(line: str, around: str, most: int = 25) -> str:
    """At most 25 words of a line, copied exactly, with the ones that matter in the middle."""
    words = line.split()
    if len(words) <= most:
        return line
    before = len(line.partition(around)[0].split())
    start = min(max(0, before - most // 2), len(words) - most)
    return " ".join(words[start : start + most])


# Is anyone still there?

_MONTHS = "January February March April May June July August September October November December"
_MONTH = rf"(?<![a-z])(?P<month>{'|'.join(f'{m[:3]}(?:{m[3:]})?' for m in _MONTHS.split())})\.?"
_DAY = r"\b(?P<day>\d\d?)(?:st|nd|rd|th)?"
_THIS_CENTURY = r"(?P<year>20\d\d)(?!\d)"
_DATES = (
    re.compile(rf"{_MONTH} {_DAY},? {_THIS_CENTURY}", re.IGNORECASE),
    re.compile(rf"{_DAY} {_MONTH},? {_THIS_CENTURY}", re.IGNORECASE),
    re.compile(rf"(?<!\d)(?P<month>\d\d?)[/.-](?P<day>\d\d?)[/.-]{_THIS_CENTURY}"),
    re.compile(r"(?<!\d)(?P<year>20\d\d)-(?P<month>\d\d)-(?P<day>\d\d)"),
)
_MONTH_AND_YEAR = re.compile(rf"{_MONTH},? {_THIS_CENTURY}", re.IGNORECASE)
_CALENDAR = re.compile(rf"{_MONTH_AND_YEAR.pattern}|\b(prev(ious)?|next|today)\b|\W|\d", re.I)
_STREET = r"st|street|ave|avenue|rd|road|blvd|dr|drive|ln|lane|way|ct|court|hwy|highway"
_YEAR = re.compile(  # Not in a price, phone number, forecast, graduating class or street address.
    r"(?<![\w/$.,#-])(?<!\d\d\d )(?<!\bby )(?<!until )(?<!through )(?<!class of )(?<!20\d\d and )"
    r"(20\d\d)(?![\w/%]|[.,]\d)"
    rf"(?!(?: [\w.]+){{1,3}} (?:{_STREET})\b)",
    re.IGNORECASE,
)
_NOT_NEWS = re.compile(
    r"\u00a9|\(c\)|copyright|rights reserved|powered by|designed by|cookie|privacy|terms of", re.I
)


def sign_of_life(site: Site, today: dt.date) -> Quote | None:
    """The latest thing on the site that's dated in the last two years, or is still to come.

    A copyright year isn't one, because most sites raise it by themselves. Nor is today's date or
    this month's calendar. If the pages show no date, the site's own list of them may.
    """
    # What has happened says more than what's announced, and later says more than earlier.
    dated = (
        ((day <= today, day), page.url, line, text, written)
        for page in site.pages
        for line in page.lines
        if not _NOT_NEWS.search(line)
        for day, text, written in _dates(line, today)
        if abs(day - today) <= _TWO_YEARS
    )
    if best := max(dated, key=lambda found: found[0], default=None):
        _, url, line, text, written = best
        return Quote(url, _shorten(line, text), written)
    # Some sites claim that everything changed today.
    edited = next((day for day in site.edits if day < today - dt.timedelta(days=1)), None)
    if edited and today - edited <= _TWO_YEARS:
        return Quote(site.list_url, edited.isoformat(), edited.isoformat())
    return None


def _dates(line: str, today: dt.date) -> Iterator[tuple[dt.date, str, str]]:
    """The dates in a line: the day, how it's written there, and as YYYY, YYYY-MM or YYYY-MM-DD."""
    found = False
    for pattern in _DATES:
        for match in pattern.finditer(line):
            try:
                day = dt.date(int(match["year"]), _number(match["month"]), int(match["day"]))
            except ValueError:
                continue
            found = True
            if abs(day - today) > dt.timedelta(days=1):
                yield day, match.group(), day.isoformat()
    if found:
        return
    months = list(_MONTH_AND_YEAR.finditer(line))
    # A calendar shows this month and leads to the next, whether or not anyone's there.
    is_calendar = bool(months) and not _CALENDAR.sub("", line)
    for match in months:
        month = dt.date(int(match["year"]), _number(match["month"]), 1)
        apart = abs((month.year - today.year) * 12 + month.month - today.month)
        if apart > is_calendar:
            yield month, match.group(), f"{month:%Y-%m}"
    if not months and len(line.split()) > 1:
        for match in _YEAR.finditer(line):
            yield dt.date(int(match[1]), 1, 1), match[1], match[1]


def _number(month: str) -> int:
    if month.isdigit():
        return int(month)
    return [name[:3] for name in _MONTHS.split()].index(month[:3].capitalize()) + 1


_SENTENCE = re.compile(r"[^.!?]+(?:[.!?](?!\s)[^.!?]*)*")
_THE_GROUP = re.compile(
    r"\b(we|our|this (site|website)|(the|this) (association|chapter|club|corporation|foundation"
    r"|fund|group|league|nonprofit|organi[sz]ation|society))\b",
    re.IGNORECASE,
)
_CLOSED = re.compile(
    r"\bclos(ed|ing) (for good|permanently|(its|our|their) doors)\b|\bpermanently closed\b"
    r"|\bceased (all )?operations?\b"
    r"|\b(has|have|had|is|are|was|were)( \w+ly| now| since)?( been)?( \w+ly)?"
    r" (dissolved|disbanded)\b"
    r"|\bno longer (active|operating|in operation|in existence|exists?)\b",
    re.IGNORECASE,
)


def says_it_closed(target: Target, site: Site) -> Quote | None:
    """Where the site says that the group itself has closed, not a school or theater long ago."""
    for page in site.pages:
        for line in page.lines:
            if not _CLOSED.search(line):
                continue
            for sentence in _SENTENCE.findall(line):
                if not (match := _CLOSED.search(sentence)):
                    continue
                who = sentence[max(0, match.start() - 80) : match.start()]
                is_theirs = _THE_GROUP.search(who) or names.find(target.name, who)
                years = [int(year) for year in re.findall(r"\b(?:1[89]|20)\d\d\b", sentence)]
                if is_theirs and (not years or max(years) >= target.last_filed.year):
                    return Quote(page.url, _shorten(line, match.group()))
    return None


# How to reach them

_ROLES = {
    "treasurer": "the treasurer", "president": "the president", "chair": "the chair",
    "director": "the director", "secretary": "the secretary", "officers": "the officers",
    "board": "the board",
}  # fmt: skip
_GENERAL = re.compile(
    r"info|contact(us)?|hello|(e?mail|office|admin)|inquir(y|ies)|enquiries|help|questions?|support"
)
_FREE = (
    "gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "aol.com", "icloud.com", "msn.com",
    "comcast.net", "att.net", "verizon.net", "sbcglobal.net", "me.com", "live.com", "ymail.com",
    "protonmail.com", "proton.me", "cox.net", "charter.net", "bellsouth.net", "earthlink.net",
    "frontier.com", "optonline.net", "mac.com", "gmx.com", "zoho.com", "juno.com",
)  # fmt: skip
_NOT_THEIRS = re.compile(
    r"(no-?reply|do-?not-?reply|postmaster|abuse|privacy)@.*"
    r"|(your\.?(name|email)|user(name)?|someone|john\.?doe)@.*"
    r"|www\..*"  # Somebody mixed up an address and a website.
    r"|.{1,5}@gmail\.com"  # Gmail has no addresses this short.
)
_NO_THANKS = re.compile(
    r"\bunsolicited\b[^.]{0,40}\b(e-?mail|mail|messag|offer|advert|solicit|communicat|contact)"
    r"|\bno ([\w/-]+,? ){0,4}solicit(ing|ors?|ations?)\b"
    r"|\bnot be used for ([\w/-]+,? ){0,4}(solicit|advert|market)"
    r"|\b(address(es)?|e-?mails?) [^.]{0,20}\bnot be used for commercial\b"
    r"|\bno ([\w/-]+,? ){0,3}(bulk|commercial|junk|marketing|promotional|sales) (e-?mail|messag)"
    r"|\b(e-?mails?|messages?) (that|which) (is|are) unsolicited\b"
    r"|(\bnot|n['\u2019]t|\bnever) (accept|allow|permit|want|welcome) ([\w/-]+,? ){0,4}solicit"
    # Not "during events". That's a rule for the members.
    r"|\bsolicit(ing|ations?)( of any kind| (by|via) [\w-]+)? (is|are|will be) (strictly )?"
    r"(prohibited|forbidden|unwelcome|ignored|deleted|not (accepted|allowed|permitted|welcome))\b"
    r"|\bnot (solicit|spam) (us|me)\b|\bno spam,? please\b|\bplease,? no spam\b"
    r"|(\bplease do not send|\bnot send us) (\w+ )?(bulk|commercial|marketing|promotional|junk)\b"
    r"|\bharvest(ing|ed)? (of )?(e-?mail|address)|\baddresses\b[^.]{0,60}\bharvested\b"
    r"|\baddresses from (this|our) (web ?)?(site|page)\b"
    # The notice that US law gives a website to say so: 15 U.S.C. 7704(b)(1)(A).
    r"|\botherwise transfer addresses\b|\benabling others to initiate\b",
    re.IGNORECASE,
)
_NOT_A_ROLE = re.compile(
    r"(key|skate|snow|surf|bill|card|wake|dash|clip|paddle|star|over|white|black|chalk)board"
    r"|wheelchair|armchair|director(y|ies)"
)


class Contact(NamedTuple):
    kind: str
    value: str
    reaches: str
    confidence: str
    quote: Quote


def best_contact(site: Site, is_surely_theirs: bool) -> Contact | None:
    """The way in that's likeliest to reach whoever runs the group today.

    An email address counts only at the site's own name or at a mail provider. Others tend to belong
    to a web designer, a partner or a parent organization. On one page of a school's or town's site,
    its own name isn't the group's, and neither is its form. And whoever says they don't want email
    from strangers gets none.
    """
    if any(_NO_THANKS.search(line) for page in site.pages for line in page.lines):
        return None
    own = host_of(site.pages[0].url)
    ranked = []
    for order, page in enumerate(site.pages):
        for address in page.addresses:
            user, _, host = address.partition("@")
            is_own = site.is_whole and _is_same_name(host, own)
            if _NOT_THEIRS.fullmatch(address) or not (is_own or host in _FREE):
                continue
            title = _NOT_A_ROLE.sub("", user)
            role = next((who for word, who in _ROLES.items() if word in title), "")
            general = _GENERAL.fullmatch(re.sub(r"[^a-z]", "", user)) is not None
            rank = (not role, not is_own, not general, order)
            ranked.append((rank, page, address, role, is_own, general))
    if ranked:
        _, page, address, role, is_own, general = min(ranked, key=lambda entry: entry[0])
        reaches = role or ("whoever reads the group's mail" if general else "someone at the group")
        confidence = "high" if is_surely_theirs and (is_own or role) else "medium"
        return Contact(
            "email", address, reaches, confidence, Quote(page.url, _line_with(page, address))
        )
    for page in site.pages:
        if site.is_whole and page.takes_messages and page.url.startswith("https://"):
            words = page.title or next(iter(page.lines), "")
            return Contact(
                "web form",
                page.url,
                "whoever reads the group's form",
                "medium",
                Quote(page.url, _shorten(words, words.split()[0] if words else "")),
            )
    return None


def _is_same_name(host: str, own: str) -> bool:
    """Whether an address's host and the site's differ at most in the ending, as in "club.com" and
    "club.org". If it's the site's own, only cut short, no mail can get there."""
    is_short = host.count(".") == own.count(".") == 1
    is_cut_off = host != own and own.startswith(host)
    return host == own or (is_short and not is_cut_off and host.split(".")[0] == own.split(".")[0])


def _line_with(page: Page, address: str) -> str:
    """The words around an address. If it's only behind a link, the address itself."""
    for line in page.lines:
        if (at := line.lower().find(address)) >= 0:
            return _shorten(line, line[at : at + len(address)])
    return address


# Putting it together


def examine(target: Target, site: Site, today: dt.date) -> dict[str, Any]:
    """What a site says about a group, in the same format as Claude's research."""
    named = names_the_group(target, site)
    place, is_precise = shows_the_place(target, site, named[1] if named else "") or (None, False)
    elsewhere = None if place else shows_another_place(site)
    not_theirs = is_someone_elses(site)
    closed, alive = says_it_closed(target, site), sign_of_life(site, today)
    contact = best_contact(site, is_precise) if named else None
    is_doubtful = elsewhere or not_theirs
    return {
        "name": _as_written(named[1]) if named else None,
        "same_group": "no page found" if not named else "unsure" if is_doubtful else "yes",
        "same_group_evidence": [
            *_claims("The website the group gave the IRS shows its name", named and named[0]),
            *_claims("It also shows where the group is", place if named else None),
            *_claims(_ELSEWHERE, named and elsewhere),
            *_claims(_SOMEONE_ELSES, named and not_theirs),
        ],
        "activity": "closed" if closed else "active" if alive else "unknown",
        "activity_evidence": _claims("It says it has closed", closed)
        or _claims(
            "The site's list of its pages says when it was last changed"
            if alive and alive.url == site.list_url
            else "Something on it is recent",
            alive,
        ),
        "contact": {
            "kind": contact.kind,
            "value": contact.value,
            "reaches": contact.reaches,
            "confidence": contact.confidence,
            "evidence": _claims("The site gives this contact", contact.quote)[0],
        }
        if contact
        else None,
        "summary": "Read by plain code on the website the group gave the IRS."
        + ("" if site.is_whole else " It's only a page of a bigger site.")
        + ("" if place or elsewhere else " The site doesn't say where the group is.")
        + (
            " Apart from the group's name, the site shows neither its town nor its tax ID."
            if place and not is_precise
            else ""
        ),
    }


_ELSEWHERE = "But the only place it mentions is in another state"
_SOMEONE_ELSES = "But it says that it isn't the group's"


def _as_written(spelled: str) -> str | None:
    """The group's own spelling of its name, unless it's all in one case or looks cut off."""
    is_plain = re.fullmatch(r"[^\W_][\w &'\u2019.,/%-]*", spelled) is not None
    return spelled if is_plain and spelled not in (spelled.upper(), spelled.lower()) else None


def _claims(claim: str, quote: Quote | None) -> list[dict[str, Any]]:
    if quote is None:
        return []
    return [{"claim": claim, "date": quote.date or None, "url": quote.url, "quote": quote.text}]


CONTACT = "a contact to check"


def outcome(answer: dict[str, Any]) -> str:
    """How a site turned out, in a few words, for the totals."""
    if answer["same_group"] == "no page found":
        return "the site doesn't show the group's name"
    if answer["activity"] == "closed":
        return "the site says the group has closed"
    if answer["same_group"] == "unsure":
        reason = answer["same_group_evidence"][-1]["claim"]
        return {
            _ELSEWHERE: "the site only mentions places in other states",
            _SOMEONE_ELSES: "someone else runs the site now",
        }[reason]
    if answer["activity"] == "unknown":
        return "nothing on the site is dated in the last two years"
    if answer["contact"] is None:
        return "no address or form to write to"
    return CONTACT


def checks(answer: dict[str, Any]) -> dict[str, Any]:
    """The quotes were copied from the pages just now, so they're on them."""
    count = len(answer["same_group_evidence"]) + len(answer["activity_evidence"])
    found = PageCheck.FOUND
    contact = answer["contact"]
    return {"claims": [found] * (count + bool(contact)), "contact": found if contact else None}


def worth_reading(targets: Iterable[Target], givers: Mapping[str, int]) -> list[Target]:
    """Groups with a site of their own.

    `givers` says how many groups gave the IRS each site, whether or not they're at risk. One that
    several gave belongs to none of them.
    """
    return [
        target
        for target in targets
        if target.website
        and not is_walled(target.website)
        and givers[visit.same_site(target.website)] <= 1
    ]


# Reading them all


class OfflineError(Exception):
    """It isn't the websites that don't open. It's us."""


_SUSPICIOUSLY_MANY = 20
"""When this many sites in a row don't open, we check whether we're online at all."""


def is_online() -> bool:
    try:
        pages.download("https://www.irs.gov/robots.txt")
    except PageError as error:
        return error.status is not None
    return True


def run(
    store: Store,
    targets: Sequence[tuple[int, Target]],
    today: dt.date,
    workers: int = 24,
    say: Callable[[str], None] = print,
    read: Callable[[str], Site] = visit.read_site,
) -> None:
    """Read each group's website, and save what came of it at once.

    Each comes with its place in the random order that results are kept in. A site is read once, so
    a run that was stopped goes on where it left off. Sites on one host are read one after another.
    """
    by_host: dict[str, list[tuple[int, Target]]] = {}
    for place, target in targets:
        by_host.setdefault(host_of(target.website), []).append((place, target))
    done: queue.SimpleQueue[_Outcome] = queue.SimpleQueue()
    stop = threading.Event()

    def look_at_all(group: Sequence[tuple[int, Target]]) -> None:
        how, answer = "", None
        for place, target in group:
            if stop.is_set():
                return
            if how != visit.TOO_BUSY:  # Then it's too busy for its other sites as well.
                time.sleep(visit.PAUSE if how else 0)
                how, answer = _look(target, today, read)
            done.put(_Outcome(place, target, how, answer))

    count = found = 0

    def save(outcomes: Iterable[_Outcome]) -> None:
        nonlocal count, found
        for place, target, how, answer in outcomes:
            store.save_site(target, place, how, answer, checks(answer) if answer else None)
            count, found = count + 1, found + (answer is not None)
            if count % 100 == 0 or count == len(targets):
                say(f"{count:,} of {len(targets):,} sites read. Contacts to check: {found}")

    pool = ThreadPoolExecutor(workers)
    unsaved: list[_Outcome] = []
    try:
        for group in by_host.values():
            pool.submit(look_at_all, group)
        for left in reversed(range(len(targets))):
            unsaved.append(done.get())
            if unsaved[-1].how in _MAYBE_US:
                if left and len(unsaved) < _SUSPICIOUSLY_MANY:
                    continue  # We'll know when another one opens.
                if not is_online():
                    raise OfflineError("this computer seems to be offline. Run it again later")
            save(unsaved)
            unsaved.clear()
    except KeyboardInterrupt:
        say("Stopping, once the sites that are being read right now are done.")
        stop.set()
        pool.shutdown()
        # If a site doesn't open just now, that may be why someone wants to stop.
        late = [*unsaved, *(done.get() for _ in range(done.qsize()))]
        save(outcome for outcome in late if outcome.how not in _MAYBE_US)
        raise
    finally:
        stop.set()
        pool.shutdown()


class _Outcome(NamedTuple):
    place: int
    target: Target
    how: str
    answer: dict[str, Any] | None


def _look(
    target: Target, today: dt.date, read: Callable[[str], Site]
) -> tuple[str, dict[str, Any] | None]:
    """How a site turned out, and the answer if it gave a contact to check."""
    try:
        site = read(target.website)
        answer = examine(target, site, today)
    except SiteError as error:
        return str(error), None
    except Exception:  # One broken site mustn't keep all the others from being read.
        return UNREADABLE, None
    if (how := outcome(answer)) == CONTACT:
        return how, answer
    return site.missed or how, None  # What's missing may be on the part we couldn't read.


UNREADABLE = "the site can't be read"
WORTH_ANOTHER_TRY = (visit.NOT_OPEN, visit.HALF_OPEN, visit.TOO_BUSY, UNREADABLE)
"""Reasons that may not last. A site that turns programs away has given its answer."""
_MAYBE_US = (visit.NOT_OPEN, visit.HALF_OPEN)
"""Reasons that our own connection may be to blame for."""


def totals_to_markdown(store: Store) -> str:
    """How the websites turned out, with no group named."""
    outcomes = Counter(store.sites().values())
    findings = [finding for finding in store.findings() if finding.source is Source.WEBSITE]
    kinds = Counter(finding.answer["contact"]["kind"] for finding in findings)
    everyone = outcomes.total()
    others = [(how, count) for how, count in outcomes.most_common() if how != CONTACT]

    def line(label: str, count: int) -> str:
        return f"| {label} | {count:,} | {count / max(1, everyone):.0%} |"

    return "\n".join(
        [
            f"# Contacts on the websites of {everyone:,} groups",
            "",
            "No group is named here, on purpose.",
            "",
            "| Result | Groups | Share |",
            "| --- | ---: | ---: |",
            line("**A contact to check**", outcomes[CONTACT]),
            *(line(f"- by {kind}", count) for kind, count in kinds.most_common()),
            line("No contact", everyone - outcomes[CONTACT]),
            *(line(f"- {how}", count) for how, count in others),
            "",
            *survey.hand_checked(findings),
        ]
    )
