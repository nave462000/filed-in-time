# Filed in Time

[![CI](https://github.com/nave462000/filed-in-time/actions/workflows/ci.yml/badge.svg)](https://github.com/nave462000/filed-in-time/actions/workflows/ci.yml)

Every year, roughly 20,000 to 35,000 small US nonprofits lose their tax-exempt status for not filing
a short, free online form. Some have closed and won't miss it. Others are garden clubs, youth teams
and alumni chapters that are still going, where the volunteer who used to file has moved on and
nobody told the next one.

This project uses public IRS data to find the groups about to lose their status, and works out how
to reach someone who can still fix it.

> **Did you get an email from us?** [Here's how to check it](docs/got-an-email.md), without taking
> our word for anything.

## The problem

- A nonprofit that misses its yearly IRS filing three times in a row
  [loses its tax-exempt status automatically](https://www.irs.gov/charities-non-profits/automatic-revocation-of-exemption)
  on the third due date. There's no appeal. Getting it back means applying again, for a fee of
  [$275 or $600](https://www.irs.gov/charities-non-profits/form-1023-and-1023-ez-amount-of-user-fee).
- Most groups that normally take in $50,000 or less a year can file
  [Form 990-N](https://www.irs.gov/charities-non-profits/annual-electronic-filing-requirement-for-small-exempt-organizations-form-990-n-e-postcard),
  the "e-Postcard". It's free, and there's no penalty for filing it late.
- One filing before that third deadline is enough to stop the loss.
- The IRS mails a reminder to the address on file. In a group run by volunteers, that can be the
  home of someone who left years ago.

For most of the groups at risk today, the deadline is **May 17, 2027**.

## Check your own groups

Whether you look after one group or forty, this shows which ones are about to lose their status. You
need Python 3.11 or later and about 600 MB of disk. There's nothing else to install.

```bash
git clone https://github.com/nave462000/filed-in-time && cd filed-in-time
```

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install .
```

Give it a tax ID (EIN), or a text or CSV file with as many as you like:

```bash
filed-in-time check my-groups.csv
```

For each group it says how things stand, and by which day to file at the latest. Then it says how.
For three made-up groups, it starts like this:

```text
3 tax IDs, checked against public IRS files published between December 7, 2026 and December 24, 2026. The newest filings may be missing.

AT RISK. Without a filing by the day shown, the tax-exempt status is lost:
- 00-0000001  MAPLE STREET GARDEN CLUB, Oakland, CA: file by May 17, 2027, last filed for 2023

STATUS LOST:
- 00-0000003: lost on May 15, 2026

NOT AT RISK:
- 00-0000002  RIVERSIDE CHESS CLUB, Oakland, CA: last filed for 2025

HOW TO FILE
```

**Your list stays on your computer.** The first time, the program downloads the IRS's public files,
which can take a few minutes. It looks your groups up in those, and saves and sends nothing about
them.

Is something missing or wrong? [Tell us](https://github.com/nave462000/filed-in-time/issues/new?template=check.yml),
but please don't name a group. Everyone can read it.

## What the data shows

From IRS files published December 7 to 24, 2026
([all totals](results/2026-12-30.md), [how they're worked out](docs/data.md)):

| Groups on course to lose their status | |
|---|---:|
| In the next 12 months | 34,322 |
| On May 17, 2027 | 24,506 |
| On May 17, 2027, in California | 2,850 |

**The rule holds up.** Run on the IRS's list from January 2026, it picks out 22,337 groups heading
for the May 15, 2026 deadline. By December:

| What happened to them | Groups | Share |
|---|---:|---:|
| Lost their status that day | 14,709 | 66% |
| Filed on their own | 4,368 | 20% |
| Left the IRS's list | 2,543 | 11% |
| No change | 717 | 3% |

So about one in five sorts it out without help. That's the number a message has to beat. It won't
ever reach 100%, because many of these groups have closed. The files can't say which, so looking
for a sign of life is part of the research step.

Many of them wait until the deadline is close. By April, [only 7% to 8% of single
groups](results/2026-12-29-pace.md) have filed, so that's what [our test](docs/test-plan.md)
compares against.

**Parent organizations are the place to start.** Chapters of a larger organization filed on their
own 32% of the time, against 18% for independent groups, and one email to a head office can reach
many of them. Ten of the 515 parents with a chapter at risk account for 42% of the losses to expect
by May 17. At four of those ten, most of the chapters at risk stopped filing together, which points
to a cause the head office can fix ([what we found](docs/parents.md)).

**A head office can take its chapters down with it.** If it loses its status, so do all its chapters,
even those that have filed every year. Twelve head offices with 464 chapters are due by May 17
([more about that](docs/parents.md#when-the-head-office-itself-is-at-risk)).

**It has a blind spot.** The rule caught 55% of the small groups that lost their status that day.
Nearly all the rest had never filed anything, so they don't appear in the file it reads. Another
15,698 groups are in that position now, and this project doesn't cover them yet.

**Losing status is usually for good.** Of the groups that had filed e-Postcards and lost their
status in 2023, 19% have had it restored.

## Where the project stands

| Step | What it does | |
|---|---|---|
| 1. Find | Downloads the IRS files, applies the rule and checks it against last year | Done |
| 2. Parents | Ranks parent organizations by the chapters they're likely to lose, and drafts an email to each | Done |
| 3. Research | Looks for a current public contact for each group, with a source for every claim | [601 contacts](results/2026-12-29-websites.md) from the groups' own websites, six of them [left out](docs/screening.md) since. The deeper search with Claude is built, not yet run |
| 4. Review | Shows the owner each draft beside its evidence, to approve, edit or reject | Done |
| 5. Send | Sends approved messages only, reads the replies and drafts answers | Built. How many went out, and what came back, will be in [the results](results) |
| 6. Measure | Compares filing rates between groups told in February and groups told in April | Built, and [the plan](docs/test-plan.md) is fixed. Nothing measured yet |

Planned after that: [money states are holding for nonprofits](docs/milestones/unclaimed-money.md).

## See the totals

Install it [as above](#check-your-own-groups). This downloads some more public files, about 1 GB in
all:

```bash
filed-in-time fetch
```

```bash
filed-in-time report
```

The report takes under a minute. Your totals will differ a little from the ones above, because the
IRS updates its files every month.

[Looking for contacts](docs/research.md) on the groups' own websites is free. The deeper search
needs a Claude API account, and [sending](docs/sending.md) needs a mailbox.

## Rules this project keeps

- **A person approves every message**, for that exact text and recipient. Changing a word cancels
  the approval ([how that works](docs/review.md)).
- **No tax advice from an AI model.** What messages say about filing comes from fixed texts with
  links to irs.gov: [the filing steps](src/filed_in_time/filing_instructions.txt) and
  [answers to common questions](src/filed_in_time/reviewed_answers.toml).
- **Messages never ask for money, logins or documents.** They say who is writing, that it isn't the
  IRS, and how to opt out.
- **One message and at most one reminder.** Nothing more after a reply, an opt-out or a filing
  ([everything that's checked](docs/sending.md)).
- **Some groups hear nothing from us.** Anyone the US government has sanctioned or barred is
  [left out](docs/screening.md). So is every charity that may not operate in California, even if only
  its paperwork is late. A person also searches for charges and lawsuits before anyone is written to.
  In doubt, a group is left out.
- **No list of at-risk groups is published here.** It would mostly help scammers. This repository
  holds totals only.
- **Officers' names and home addresses stay out.** The IRS files contain them, and the code never
  loads those columns.

## Working on it

```bash
uv sync && uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
```

The tests run on [made-up files](tests/fixtures) in the IRS's exact layout, so they need no
download. To see how it all fits together, read [a whole season in
miniature](tests/test_season.py). [Another test](tests/test_public_repository.py) checks that no
real EIN, contact detail, data file or secret has been committed. Run it before you push: this
repository is public. [The guide for contributors](CONTRIBUTING.md) covers pull requests and reviews.

| Path | What's there |
|---|---|
| [`deadlines.py`](src/filed_in_time/deadlines.py) | When a group's third missed filing costs it its status |
| [`risk.py`](src/filed_in_time/risk.py) | Who counts as at risk |
| [`check.py`](src/filed_in_time/check.py) | How someone's own groups stand |
| [`screening.py`](src/filed_in_time/screening.py) | Who is left out, because a public authority has acted against them |
| [`backtest.py`](src/filed_in_time/backtest.py) | What became of last year's groups |
| [`irs.py`](src/filed_in_time/irs.py), [`names.py`](src/filed_in_time/names.py) | Readers for the IRS files, and comparing names that each source writes its own way |
| [`sources.py`](src/filed_in_time/sources.py), [`snapshot.py`](src/filed_in_time/snapshot.py) | Dated downloads, and the monthly copy needed to measure results |
| [`report.py`](src/filed_in_time/report.py) | Totals |
| [`parents.py`](src/filed_in_time/parents.py) | The ranking of parent organizations |
| [`outreach.py`](src/filed_in_time/outreach.py) | Turns research into drafts |
| [`messages.py`](src/filed_in_time/messages.py) | The fixed wording, and the checks every message has to pass |
| [`visit.py`](src/filed_in_time/visit.py), [`robots.py`](src/filed_in_time/robots.py) | Reads a group's own website, politely and under the site's own rules for programs |
| [`websites.py`](src/filed_in_time/websites.py) | Judges whether that gives a contact worth checking |
| [`claude.py`](src/filed_in_time/claude.py) | One bounded Claude call with a fixed answer format, and its cost |
| [`research.py`](src/filed_in_time/research.py) | Asks Claude for a group's current contact, with web search and page views |
| [`survey.py`](src/filed_in_time/survey.py), [`pages.py`](src/filed_in_time/pages.py) | Runs the research within a budget, and checks every quote against its page |
| [`store.py`](src/filed_in_time/store.py) | The private database, and the rules about approval |
| [`review.py`](src/filed_in_time/review.py), [`review_pages.py`](src/filed_in_time/review_pages.py) | The page where the owner decides |
| [`sending.py`](src/filed_in_time/sending.py), [`mail.py`](src/filed_in_time/mail.py) | When a message may go out, and the mail connection |
| [`replies.py`](src/filed_in_time/replies.py), [`answers.py`](src/filed_in_time/answers.py) | Sorts what comes back, and puts answers together from reviewed texts |
| [`trial.py`](src/filed_in_time/trial.py) | The test plan as code: who hears when, and the result |
| [`pace.py`](src/filed_in_time/pace.py) | How soon earlier years' groups filed without help |

## License

[MIT](LICENSE). This project is independent. It isn't part of the IRS, endorsed by it or
connected to it.
