# The page for head offices

Many chapters, posts and clubs belong to a larger organization, and its head or state office could
warn them in time. [The page](index.html) shows such an office which of its chapters are close to
losing their status, and writes a message for each. It needs no installation.

## How it works

An example with made-up clubs opens in one click, so nobody has to download anything before they
know what they'll get. For its own chapters:

1. The office downloads the IRS's list for its state from irs.gov. That's one file, from under 1 MB
   to 36 MB.
2. It opens the file on the page and types its name.
3. It sees who has to file and by when, and copies a message for each.

If the organization that holds the group exemption is at risk itself, the page says that first. All its
chapters [would lose their status with it](parents.md#when-the-head-office-itself-is-at-risk), even those
that are up to date.

Everything happens in the office's own browser. The page doesn't allow itself to connect to
anything, so it can't send anything either, and we can't see who uses it. No list of groups is
published with it.

The messages are the office's own. It sends them to its own chapters, under its own name. So they
don't have what [our messages](sending.md) need, such as a way to opt out.

## If someone would rather ask

Some people won't download a file from a page they don't know. Once `OWNER` in
[page.js](page.js) has a name and the project's email address, the page also offers to send the list
by email. When someone writes:

1. Find the organization's public address on its own website. Only that address gets the list,
   whoever asked. It says which chapters are in trouble, and a scammer would like to know that too.
2. Add the organization to `data/parents.toml`, and run `filed-in-time parents --draft`.
3. Read, change and approve the email on the review page, like any other.

## Are the dates right?

A wrong date could cost a group its status, so the page doesn't work out any due date itself. They
come from [a table](due-dates.js) that [this project's tested
code](../src/filed_in_time/deadlines.py) writes. [The tests](../tests/test_page.py) compare what the
page says with that code.

On December 30, 2026 we also compared the two on the IRS's lists of December 7. For all 1,990,059
groups, on three different days, they agreed.

And we checked it against what happened. Of the chapters that lost their status between January 15 and
December 7, 2026, the IRS's list of January 2026 had a last filing for 1,725. For 1,690 of them (98%), the
page would have named exactly the day they lost it. Another 32 lost it later, and 3 lost it earlier.
That's one more reason why the messages ask a chapter to file in the next few weeks, and not just before
the deadline. If a chapter has changed its tax year, there are [two possible
days](data.md#who-counts-as-at-risk), and the page names the earlier one.

## What it can't tell

- **A chapter with nothing on the list.** The page gives no date for it and suggests asking. A
  quarter of the chapters that lost their status in that time were like that.
- **The newest filings.** The IRS updates the list about once a month. About 3% of the chapters that
  look close to losing their status have filed in the meantime. So every date comes with a way to
  check it.
- **A return for all chapters.** If the head office files one, chapters in it can look behind
  although they aren't. The page says so, because only the office knows.
- **More time.** After a storm or a fire, the IRS often [moves the deadlines of whole
  counties](https://www.irs.gov/newsroom/tax-relief-in-disaster-situations). A group can also ask for
  more time for a longer form. The page knows neither, so its date can be too early then.
- **Private foundations.** They file Form 990-PF, and the page doesn't check that. Of the 393,189
  chapters on the lists, one is a private foundation.

## Working on it

[check.js](check.js) does the thinking, and [page.js](page.js) shows it. Everything the page says
about filing is in [wording.js](wording.js). It was checked against irs.gov on December 30, 2026, and
a test fails if a word of it changes. Check it again before you update the test.

The tests open the page in Chrome and use it like a head office would. If they can't find Chrome, set
`CHROME` to the path of the program.
