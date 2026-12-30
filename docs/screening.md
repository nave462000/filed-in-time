# Who we don't write to

Losing tax-exempt status this way is about missed forms, not wrongdoing. Still, some of the groups on
course to lose it have been barred, sanctioned or accused of fraud, and the owner doesn't want to
contact those or help them. So nobody hears from us before all of this has happened:

1. **The IRS still counts them as active.** That's where [the rule](data.md#who-counts-as-at-risk)
   starts, so it never picks a group whose status the IRS has already taken away, for whatever reason.
2. **They're on none of the lists below.** [Plain code](../src/filed_in_time/screening.py) checks,
   again and again until the message leaves.
3. **A person has searched for trouble.** Nothing can be confirmed or approved without an answer.
4. **A person has approved the message**, for that exact text and address.

## The lists

Of the 34,328 groups at risk in the next 12 months, 981 are left out
([the totals](../results/2026-12-29.md#groups-that-hear-nothing-from-us)):

| List | Who is left out | Matched by | Groups |
|---|---|---|---:|
| [Consolidated Screening List](https://www.trade.gov/consolidated-screening-list) of the Treasury, State and Commerce departments | Everyone under US sanctions or export limits, for terrorism or anything else | Name or alias, EIN | 3 |
| [Terrorist Exclusion List](https://www.state.gov/terrorist-exclusion-list/), and [charities the IRS has suspended for terrorism](https://www.irs.gov/charities-non-profits/charitable-organizations/suspensions-pursuant-to-code-section-501p) | Everyone on them | Name or alias | 0 |
| [Federal exclusions](https://sam.gov/content/exclusions), and [the health department's own](https://oig.hhs.gov/exclusions/) | Organizations that any federal agency has suspended or barred, for fraud or otherwise, also while a case is pending | Name | 7 |
| [California's Attorney General](https://oag.ca.gov/charities/reports) | Charities whose registration is suspended or revoked | EIN* | 322 |
| | Charities ordered to stop | EIN* | 6 |
| | "Delinquent" charities, which may not operate until their yearly paperwork is complete | EIN* | 464 |
| [California's Franchise Tax Board](https://www.ftb.ca.gov/file/business/types/charities-nonprofits/revoked-entity-list.html) | Groups whose state tax exemption was revoked | Name and town | 179 |
| The owner's own list | Anyone the owner puts in `data/leave-out.txt` | EIN | 34 more |

\* One entry in six has no EIN. Those go by name, town and state.

A group on several lists is counted once. The two terrorism lists are short and rarely change, so
they're [part of the code](../src/filed_in_time/terrorism_lists.txt). The others are downloaded.

**In doubt, a group is left out.** The federal lists go by name, wherever the group is. So most of the
ten groups they leave out are probably only namesakes. That's the price of being careful. It's also
why who is left out, and why, stays in the private database: a match isn't an accusation.

**Only official lists count.** Nothing in the code judges a group by its religion, its cause, or the
country or language in its name.

**In California, late paperwork is enough.** Many "delinquent" charities have probably done nothing
worse than miss a form, like the groups this project is for. But they may not operate or raise money
there until it's in, and the owner would rather not write to anyone an authority has barred. That
leaves out 425 of the 3,873 groups at risk in California. Missed paperwork alone can also get a
registration suspended or revoked.

## When they're checked

- Before a website is read or Claude is asked, so no time or money goes to a group we won't write to.
- Again before a draft is written, before the groups are split for [the test](test-plan.md), and in
  the moment before each message goes out. A group can land on a list in the meantime, so
  `filed-in-time fetch` gets the newest copies.

Nothing goes out if we last looked for newer lists more than 45 days ago. A list that names nobody
at all counts as broken, not as good news.

A parent organization hears nothing from us if its head office is on a list, or isn't on the IRS's
list of active nonprofits. If one of its chapters is on a list, the email doesn't name that chapter.
If that happens after the email was written, it has to be written again.

## The search for trouble

We know of no national list of charges or lawsuits against nonprofits. So the owner looks. Before a
single group's contact can be [confirmed](review.md#checking-contacts), and before a message to a
parent organization can be approved, the page asks whether a search showed charges, lawsuits, fraud or
a government action. It has links that make the search, on the web and on the Justice Department's
site. "I'm not sure" leaves the group out.

**The Justice Department's own news has been read already.** On December 30, 2026, Claude went through
all 278,289 press releases the department has published since 2009. It looked for the names of 27,698
single groups at risk, and read what came up for the 201 that were written as a name. Most were part
of a longer name, or had been praised, or robbed. But for five, it was a founder, an owner, members or
a sister organization that had been convicted or had paid to settle a case. Another 29 only share a
name with someone accused. No official list had any of the 34, and none was among the
[601 contacts](../results/2026-12-29-websites.md). They're all on the owner's own list now.

That search has gaps. It left out names that are too short or too common to look for, and chapters,
which go by their parent organization's name. And it knows nothing newer.

## What nobody can rule out

- **A case that isn't public yet.** Investigations are secret until there's a charge or an order.
- **State actions outside California.** Most states keep a register of charities, but a quick search
  found only one more that publishes it as a file, [Colorado's](https://data.colorado.gov/d/37wu-kn3g).
  Three of its 29,500 organizations are marked revoked or denied, and none of those is at risk.
- **The people behind a group.** The IRS files hold officers' names, but the code
  [never loads them](data.md#files), and common names would raise false alarms.
- **Another name.** A group that goes by a name no list knows can only be found by the search.
