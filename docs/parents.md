# Parent organizations

Of the groups with a deadline by May 17, 2027, 2,629 are chapters of 515 parent organizations, such
as fraternities, veterans' groups, unions and youth sports leagues. Chapters share their parent's group
exemption, and so its group number in the IRS files. The head office should know who runs each one
today, which the IRS often doesn't.

## When the head office itself is at risk

If a head office loses its status, its group exemption ends, and [every chapter loses its status
too](https://www.irs.gov/charities-non-profits/automatic-exemption-revocation-for-nonfiling-treatment-of-subordinates-in-group-rulings),
even one that has filed every year.

It happens. Between January 15 and December 7, 2026, 18 head offices lost their status and hadn't got
it back. Eleven of them had chapters, 466 in all. In December, 2 of those chapters were still on the
IRS's list, although only 53 had been revoked for missing filings of their own.

So `filed-in-time parents` lists such head offices first. The email to one of them is about that and
nothing else, because an organization hears from us once. If its own deadline has passed, it gets no
email about its chapters either. They may all have lost their status with it.

**If the IRS has given it more time,** for example after a storm, the email still names the original
day. Nobody loses anything by filing early. Before each batch, look up the counties on [the IRS's list of
disasters](https://www.irs.gov/newsroom/tax-relief-in-disaster-situations). If one has more time, say so in
the `note` below, link the IRS's notice, and add "Please don't wait for it."

On December 30, 2026 the command found 15 that are due by May 17, 2027, with 487 chapters. But it goes
by the active list and the e-Postcards, and a long return can take months to show up there. Two of the
15 had filed in November, by the IRS's index of electronic returns
([2026](https://apps.irs.gov/pub/epostcard/990/xml/2026/index_2026.csv)), and a third showed new returns
on its own website. That leaves 12 with 464 chapters. So the review page asks you to look each one up
before you can approve an email to it.

About half of them need this. We looked at 76 head offices that stood like this 6 to 11 weeks before a
deadline in 2024, 2025 or 2026. On that day, 38 of them lost their status, and none of their 1,171
chapters is still under them. 29 filed in time.

## Ranking

After those, it sorts parents by the losses to expect:

> chapters at risk now × the share of that parent's at-risk chapters that lost their status last year

Size alone would mislead. Last year one large union had 326 chapters heading for the deadline and
316 of them filed late on their own.

A parent that had no chapters at risk last year gets the share for all parents, 52%. Many shares
rest on a handful of chapters, so we also tried pulling the thin ones toward 52%. The order moved,
but the top ten were the same ten.

The top ten account for 42% of the expected losses ([totals](../results/2026-12-30-parents.md)).
Names stay out of this repository. The command prints them locally.

## What the top ten look like up close

For each, we read the parent's own guidance for chapters and its latest Form 990.

- **They work in different ways, so they get different emails.** Four tell each chapter to file for
  itself. Two file for their chapters, so a chapter on the list is one the head office has stopped
  filing for. One files a group return. For three, we couldn't find out.
- **Some chapters lapse in blocks.** At one parent, 37 of 39 chapters all last filed for 2023. At
  two more, every chapter at risk is registered in one city. At a fourth, 27 of 40 are. In one case
  the chapters that are up to date are all registered in the city where the current secretary
  works, and the ones at risk are all in another. It looks as if they were missed when the office
  changed hands.
- **One may not be at risk at all.** Its Form 990 says it's a group return that covers every
  chapter. But the IRS files don't credit the chapters, and four of them lost their status last
  May. The return was filed under the parent's own EIN, and the IRS says a group return
  [needs a separate one](https://www.irs.gov/irb/2026-04_IRB#REV-PROC-2026-8) (Rev. Proc. 2026-8,
  section 4.07). So that email asks a question instead of telling them to file.
- **Some can't wait for May.** 102 chapters at three of the ten are due by March 15, 2027.

There's another reason to write early. New IRS rules give existing parents until January 22, 2027 to
confirm that every chapter is still affiliated with them (Rev. Proc. 2026-8, section 12.02), so head
offices should be going through their chapter lists now.

## Drafting

`filed-in-time parents --draft` writes one email for each parent in `data/parents.toml`, a private
file that a person fills in:

```toml
[[parent]]
group_number = "0042"
name = "Chess League"
chapters = "clubs"              # what the parent calls them, in the plural
who_files = "chapters"          # or "head office", "group return", "unknown"
recipient = "Membership desk"
channel = "email"               # or "web form"
address = "clubs@chess.example"
note = "One more fact about this parent, if there is one."

  [[parent.evidence]]
  claim = "Each club files for itself"
  url = "https://chess.example/tax"
  checked = 2026-12-29
```

Every parent needs at least one piece of evidence. The email lists only that parent's own chapters,
by number where they have one, because the IRS name field sometimes holds a volunteer's name.

The wording is fixed. What to say about filing comes from
[one text](../src/filed_in_time/filing_instructions.txt) checked against irs.gov on December 29,
2026, and from [another](../src/filed_in_time/office_instructions.txt) for head offices at risk,
checked on December 30. A test fails if a word of either changes without a fresh review. Before a
draft can go anywhere, `messages.problems()` checks that it still says who we are, that we aren't the
IRS, what date the data is from and how to opt out, and that it links only to irs.gov and this project.
