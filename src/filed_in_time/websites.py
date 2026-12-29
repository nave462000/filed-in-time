"""Look for a contact on a group's own website. Plain code: no model, and nothing to pay.

The address is the one the group gave the IRS on its last e-Postcard. Many of those are dead by now,
and some have passed to someone else. So a site counts only if it shows the group's name and where
it is, and has something dated in the last two years. What this finds goes to the Research tab,
where a person checks it against the site before anyone is written to.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, NamedTuple

from filed_in_time import messages, survey, visit
from filed_in_time.pages import PageCheck
from filed_in_time.research import Target
from filed_in_time.store import Source, Store
from filed_in_time.visit import Page, Site, SiteError, is_walled, site_name

_TWO_YEARS = dt.timedelta(days=731)


class Quote(NamedTuple):
    """Some words of a page, exactly as they stand there."""

    url: str
    text: str
    date: str = ""


# Comparing names

_WORD = re.compile(r"(?:[A-Za-z]\.){2,}|[^\W_]+(?:['\u2019][^\W_]+)*|%")
_ADDRESS = re.compile(
    r"(?<!\S)\S+@\S+|\b(?:https?://|www\.)\S+|(?<![\w-])[\w-]+\.(?:com|org|net|info|us)\b", re.I
)
_SMALL = (
    "the", "of", "and", "for", "in", "at", "on", "to", "a", "an",
    "inc", "incorporated", "corp", "corporation", "llc", "ltd", "limited", "nfp",
)  # fmt: skip
_EVERYWHERE = {"st": "saint", "ste": "sainte", "ft": "fort", "mt": "mount", "ctr": "center"}
_IN_NAMES = _EVERYWHERE | {
    "assn": "association", "assoc": "association", "fdn": "foundation", "soc": "society",
    "natl": "national", "intl": "international", "dept": "department", "org": "organization",
    "univ": "university", "hist": "historical", "vol": "volunteer", "elem": "elementary",
    "fest": "festival", "theatre": "theater", "centre": "center", "%": "percent",
}  # fmt: skip
_IN_TOWNS = _EVERYWHERE | {
    "n": "north", "s": "south", "e": "east", "w": "west", "sn": "san", "mtn": "mountain",
    "pt": "point", "cty": "city", "hts": "heights", "bch": "beach", "spg": "spring",
    "spgs": "springs", "spr": "springs", "isl": "island", "is": "island", "jct": "junction",
    "vlg": "village", "vly": "valley", "pk": "park", "lk": "lake", "hbr": "harbor",
    "twp": "township", "frk": "fork", "grv": "grove", "hls": "hills", "crk": "creek",
    "rch": "ranch",
}  # fmt: skip


class _Word(NamedTuple):
    plain: str
    start: int
    end: int


def _words(text: str, spelled_out: Mapping[str, str]) -> list[_Word]:
    """The words that tell one name from another, spelled one way, and where each one stands.

    Web and email addresses don't count. A parked page shows its address, too.
    """
    text = _ADDRESS.sub(lambda match: " " * len(match.group()), text)
    words = []
    for match in _WORD.finditer(text):
        letters = unicodedata.normalize("NFKD", match.group())
        plain = "".join(c for c in letters.lower() if c.isalnum() or c == "%")
        spelled = [spelled_out.get(plain, plain)]
        if plain in ("us", "usa") and match.group().isupper():
            spelled = ["united", "states"]
        # "Friends" and "Friend's" are the same as "FRIEND S", which is how the IRS writes it.
        words += [
            _Word(word.rstrip("s"), match.start(), match.end())
            for word in spelled
            if word not in _SMALL
        ]
    return words


def _find(wanted: str, line: str, spelled_out: Mapping[str, str] = _IN_NAMES) -> str:
    """The part of a line that says the same as `wanted`, even if its words are split differently.

    So "SeaGlass" is the same as "SEA GLASS".
    """
    whole = "".join(word.plain for word in _words(wanted, spelled_out))
    words = _words(line, spelled_out)
    for first, start in enumerate(words):
        joined = ""
        for word in words[first:]:
            joined += word.plain
            if joined and joined == whole:
                return line[start.start : word.end]
            if not whole.startswith(joined):
                break
    return ""


# Whose site is it?


def names_the_group(target: Target, site: Site) -> tuple[Quote, str] | None:
    """Where the site shows the group's whole name, and how it spells it."""
    article = target.name.split()[0]
    for page in site.pages:
        for line in (page.title, *page.lines):
            if spelled := _find(target.name, line):
                before, _, _ = line.partition(spelled)
                if article in ("A", "AN", "THE") and before.upper().endswith(f"{article} "):
                    spelled = before[-len(article) - 1 :] + spelled
                return Quote(page.url, _shorten(line, spelled)), spelled
    return None


def shows_the_place(target: Target, site: Site, name: str = "") -> Quote | None:
    """Where the site mentions the group's tax ID or town, or else its state.

    Best is a mention outside the group's own name, which may have the town in it.
    """
    ein = re.compile(rf"\b{target.ein[:2]}-?{target.ein[2:]}\b")
    state = _STATES.get(target.state, "")
    in_state = re.compile(rf"\b{state}\b|,\s*{target.state}\b") if state else None
    looks: tuple[Callable[[str], str], ...] = (
        lambda line: _first(ein, line),
        lambda line: _find(target.city, line, _IN_TOWNS),
        lambda line: _first(in_state, line) if in_state else "",
    )
    for ignored in dict.fromkeys((name, "")):
        for look in looks:
            for page in site.pages:
                for line in (page.title, *page.lines):
                    if found := look(line.replace(ignored, "|") if ignored else line):
                        return Quote(page.url, _shorten(line, found))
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
    before = len(line[: line.index(around)].split())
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
_STREET = r"st|street|ave|avenue|rd|road|blvd|dr|drive|ln|lane|way|ct|court|hwy|highway"
_YEAR = re.compile(  # Not in a price, phone number, forecast, graduating class or street address.
    r"(?<![\w/$.,#-])(?<!\d\d\d )(?<!\bby )(?<!until )(?<!through )(?<!class of )"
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
    for match in _MONTH_AND_YEAR.finditer(line):
        found = True
        month = dt.date(int(match["year"]), _number(match["month"]), 1)
        if (month.year, month.month) != (today.year, today.month):
            yield month, match.group(), f"{month:%Y-%m}"
    if not found and len(line.split()) > 1:
        for match in _YEAR.finditer(line):
            yield dt.date(int(match[1]), 1, 1), match[1], match[1]


def _number(month: str) -> int:
    if month.isdigit():
        return int(month)
    return [name[:3] for name in _MONTHS.split()].index(month[:3].capitalize()) + 1


_CLOSED = re.compile(
    r"\b(has|have|is|are|was|were) (now |officially |permanently |sadly )*"
    r"(closed (its|our) doors|dissolved|disbanded|permanently closed|no longer active)"
    r"|\bceased operations\b|\bpermanently closed\b",
    re.IGNORECASE,
)


def says_it_closed(site: Site) -> Quote | None:
    for page in site.pages:
        for line in page.lines:
            if match := _CLOSED.search(line):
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
    r"|.{1,5}@gmail\.com"  # Gmail has no addresses this short.
)
_NO_THANKS = re.compile(
    r"\bno (unsolicited|solicit)|unsolicited (e-?mail|messages) (is|are) not"
    r"|harvest\w* (of )?e-?mail"
    r"|(not|never) (give|sell)[^.]{0,80}(initiating|enabling others)",
    re.IGNORECASE,
)


class Contact(NamedTuple):
    kind: str
    value: str
    reaches: str
    confidence: str
    quote: Quote


def best_contact(site: Site) -> Contact | None:
    """The way in that's likeliest to reach whoever runs the group today.

    An email address counts only at the site's own name or at a mail provider. Others tend to belong
    to a web designer, a partner or a parent organization. A site that says it doesn't want email
    from strangers gets none.
    """
    if any(_NO_THANKS.search(line) for page in site.pages for line in page.lines):
        return None
    own = site_name(site.pages[0].url)
    ranked = []
    for order, page in enumerate(site.pages):
        for address in page.addresses:
            user, _, host = address.partition("@")
            is_own = _is_same_name(site_name(host), own)
            if _NOT_THEIRS.fullmatch(address) or not (is_own or host in _FREE):
                continue
            role = next((who for word, who in _ROLES.items() if word in user), "")
            general = _GENERAL.fullmatch(re.sub(r"[^a-z]", "", user)) is not None
            rank = (not role, not is_own, not general, order)
            ranked.append((rank, page, address, role, is_own, general))
    if ranked:
        _, page, address, role, is_own, general = min(ranked, key=lambda entry: entry[0])
        reaches = role or ("whoever reads the group's mail" if general else "someone at the group")
        confidence = "high" if is_own or role else "medium"
        return Contact(
            "email", address, reaches, confidence, Quote(page.url, _line_with(page, address))
        )
    for page in site.pages:
        if page.takes_messages and page.url.startswith("https://"):
            words = page.title or next(iter(page.lines), "")
            return Contact(
                "web form",
                page.url,
                "whoever reads the group's form",
                "medium",
                Quote(page.url, _shorten(words, words.split()[0] if words else "")),
            )
    return None


def _is_same_name(one: str, other: str) -> bool:
    """Whether two hosts differ only in their ending, such as club.org and club.com."""
    return one.split(".")[0] == other.split(".")[0]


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
    place = shows_the_place(target, site, named[1] if named else "")
    elsewhere = None if place else shows_another_place(site)
    closed, alive = says_it_closed(site), sign_of_life(site, today)
    contact = best_contact(site) if named else None
    return {
        "name": _as_written(named[1]) if named else None,
        "same_group": "no page found" if not named else "unsure" if elsewhere else "yes",
        "same_group_evidence": [
            *_claims("The website the group gave the IRS shows its name", named and named[0]),
            *_claims("It also shows where the group is", place if named else None),
            *_claims("But the only place it mentions is in another state", named and elsewhere),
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
        + ("" if place or elsewhere else " The site doesn't say where the group is."),
    }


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
        return "the site only mentions places in other states"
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


def worth_reading(targets: Iterable[Target]) -> list[Target]:
    """Groups with a site of their own. One that several groups gave belongs to none of them."""
    by_site: dict[str, list[Target]] = {}
    for target in targets:
        if target.website and not is_walled(target.website):
            by_site.setdefault(messages.same_address(target.website), []).append(target)
    return [sharing[0] for sharing in by_site.values() if len(sharing) == 1]


def run(
    store: Store,
    targets: Sequence[Target],
    today: dt.date,
    workers: int = 24,
    say: Callable[[str], None] = print,
    read: Callable[[str], Site] = visit.read_site,
) -> None:
    """Read each group's website, and save what came of it at once.

    Each site is read once, so a run that was stopped goes on where it left off.
    """
    before = len(store.sites())
    pool = ThreadPoolExecutor(workers)
    try:
        running = {
            pool.submit(_look, target, today, read): (position, target)
            for position, target in enumerate(targets, before + 1)
        }
        found = 0
        for count, future in enumerate(as_completed(running), 1):
            position, target = running[future]
            if future.exception():  # One broken site mustn't keep the others from being read.
                store.save_site(target, position, "the site can't be read")
                continue
            how, answer = future.result()
            if answer and how == CONTACT:
                store.save_site(target, position, how, answer, checks(answer))
                found += 1
            else:
                store.save_site(target, position, how)
            if count % 100 == 0 or count == len(targets):
                say(f"{count:,} of {len(targets):,} sites read. {found} contacts to check.")
    finally:
        pool.shutdown(cancel_futures=True)


def _look(
    target: Target, today: dt.date, read: Callable[[str], Site]
) -> tuple[str, dict[str, Any] | None]:
    try:
        site = read(target.website)
    except SiteError as error:
        return str(error), None
    answer = examine(target, site, today)
    return outcome(answer), answer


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
