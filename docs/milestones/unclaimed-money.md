# Milestone 8: money states are holding for nonprofits

**Status:** idea, tested on one state. It comes after the [California list](california-list.md).

## The problem

When a business can't reach someone it owes, it hands the money to the state. It might be an
uncashed check, a deposit or an insurance payment. The state holds it until the owner claims it,
and some of those owners are nonprofits that moved, changed officers or never knew.

Two states have already matched their own records to nonprofits:

- In 2026, New York found
  [about $10.8 million owed to more than 4,000 charities](https://ag.ny.gov/press-release/2026/attorney-general-james-and-comptroller-dinapoli-encourage-charities-and)
  and began sending them letters.
- Vermont confirmed addresses in its business records, then
  [announced checks for more than 250 nonprofits](https://www.vermonttreasurer.gov/press-releases/secretary-copeland-hanzas-and-treasurer-pieciak-announce-partnership-reunite-vermont),
  over $150,000 in all.

## What a first test found

Oklahoma publishes every record it holds. We matched its files of October 28, 2026 to the IRS's
December 2026 list of Oklahoma nonprofits:

| | Nonprofits | Owed |
|---|---:|---:|
| Matched | 687 | $1,315,282 |
| Clearly still active | 521 | $1,166,583 |
| Small: income under $250,000, or files the e-Postcard | 364 | $327,504 |

Half of the matched groups are owed less than $273. 145 are owed $1,000 or more.

A match needs the same name, after tidying common abbreviations, and the same city or ZIP code,
with only one nonprofit that fits. That is strict, so the real total is probably higher.

It still isn't proof. The street or box number also agrees for 34% of the records in the main file
and 54% in the insurance file. Every other match needs a closer look before anyone is told they
may be owed money.

## The data

| State | What it publishes | Updated |
|---|---|---|
| [Oklahoma](https://yourmoney.ok.gov/app/Oklahoma-Unclaimed-Property-Data-Portal) | Every record, with amounts, in two CSV files (473 MB and 103 MB) | Yearly |
| [California](https://www.sco.ca.gov/upd_download_property_records.html) | Every record, in CSV files split by amount. Not tested yet: the file server didn't answer our test | Every Thursday |
| [New York](https://www.osc.ny.gov/unclaimed-funds/resources/owner-name-file-request-form) | Owner names on request, without amounts | Check the form |

Other states need checking one at a time.

**Most of these records are about private people.** The reader must drop every row that doesn't
match a nonprofit as it goes, and never save or log one.

## The plan

1. **Read and match** Oklahoma and California. Report totals only, and test on made-up rows.
2. **Check 50 matches by hand.** Go on only if at least 45 are right.
3. **Start with $1,000 or more.** For smaller sums, the paperwork may not be worth a volunteer's
   time.
4. **Reach them** with the same research, review and sending steps as everything else.
5. **Measure** by watching for claimed records to leave the state's file. California's weekly file
   makes that much quicker than Oklahoma's yearly one.

## What could go wrong

- **It sounds like a scam.** "You're owed money" is what scams say. Name the state, link only to
  its own site, and explain how to search there without clicking anything. Never ask for money,
  bank details or ID.
- **Claiming takes paperwork.** California's
  [guide for businesses](https://www.sco.ca.gov/Files-UPD/guide_claim_business.pdf) asks for proof
  of the tax ID and of the signer's authority. Check each state's rules for nonprofits.
- **Never take a cut.** Claiming is free, and states regulate people who charge to find money.
- **It mustn't look official.** Nothing should suggest it comes from the state.

## Why it belongs here

The same nonprofit can be on all three lists. One project means one message covering everything,
one opt-out, and one record of who has already been contacted.
