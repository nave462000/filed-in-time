# Who we don't write to

Losing tax-exempt status this way is about missed forms, not wrongdoing. Still, some of the groups on
course to lose it have also been barred, sanctioned or stripped of a state exemption, and the owner
doesn't want to write to those. So [plain code](../src/filed_in_time/screening.py) checks every group
against public lists.

## The lists

Of the 34,328 groups at risk in the next 12 months, 508 are left out
([the totals](../results/2026-12-29.md#groups-that-hear-nothing-from-us)):

| List | Who is left out | Matched by | Groups |
|---|---|---|---:|
| [California's Attorney General](https://oag.ca.gov/charities/reports) | Charities whose registration is suspended or revoked | EIN* | 322 |
| | Charities ordered to stop | EIN* | 6 |
| [California's Franchise Tax Board](https://www.ftb.ca.gov/file/business/types/charities-nonprofits/revoked-entity-list.html) | Groups whose state tax exemption was revoked | Name and town | 179 |
| [US Treasury](https://www.treasury.gov/ofac/downloads/sdn.csv) sanctions | Organizations with a sanctioned name or alias | Name | 1 |

\* One entry in six has no EIN. Those go by name, town and state.

A group on several lists is counted once. Groups that lost their status with the IRS itself, for
whatever reason, aren't on its active list any more, so [the rule](data.md#who-counts-as-at-risk)
never picks them.

**"Delinquent" doesn't leave a group out.** In California that status only means a yearly form is
missing, and those are just the groups this project is for.

**A match isn't an accusation.** In California, missed paperwork alone can lead to a suspended or
revoked registration, and a sanctioned name can be shared by a group that has nothing to do with it.
So who is left out, and why, stays in the private database.

## When it's checked

- Before a website is read or Claude is asked, so no time or money goes to a group we won't write to.
- Again before a group's draft is written, before the groups are split for [the test](test-plan.md),
  and in the moment before each message goes out. A group can land on a list in the meantime, so
  `filed-in-time fetch` gets the newest copies.

Nothing goes out if we last looked for newer lists more than 45 days ago. A list that names nobody
at all counts as broken, not as good news.

A parent organization hears nothing from us if its head office is on a list, or isn't on the IRS's
list of active nonprofits. If only a chapter is on a list, the email to the head office still names it,
because the head office should know.

## What the lists can't show

We know of no national list of charges or lawsuits against nonprofits. Most states keep a register of
charities. A quick search found two that publish theirs as files:

- **California's** are the ones above. They take out 13% of the California groups with the May 17
  deadline.
- **[Colorado's](https://data.colorado.gov/d/37wu-kn3g)** covers about 29,500 organizations. Three are
  marked revoked or denied, and none of those is on course to lose its federal status.

So groups in other states are checked only against the Treasury's list.

News and court cases would need a search for each group, and that isn't automated. On December 29,
2026, Claude searched the web for 30 random groups that had a contact, together with words such as
"charged", "lawsuit" and "fraud". It found nothing about any of them. Groups this small are rarely in
the news. When one is, the charge is often against someone who stole from it, such as a treasurer, and
then the group is the victim.

Instead, the owner decides. Next to each contact, [the Research tab](review.md#checking-contacts) has
a link that makes that same search, and a box to leave the group out.
