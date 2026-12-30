# Test plan: do the messages help?

**Written before anything was sent.** Nothing has been measured yet.

About one in five of these groups files in the end without any help. So if some file after hearing
from us, that proves nothing. This test compares groups that have heard from us with similar groups
that haven't yet.

## The plan

1. **Who's in it.** Single groups with the May 17, 2027 deadline whose contact a person has checked
   against its sources. Chapters and parent organizations are left out, because we may have written
   to the head office. So are groups we [don't write to](screening.md), and anyone we're already in
   touch with: we've written to that address, have had an email from it, or have a message ready for
   it about a parent organization.
2. **The split.** By February 1, 2027, the groups are split in two at random, with seed 2027.
   Groups that share a contact stay together.
3. **The February half** hears from us from February 1, 2027. Three weeks later or more, one
   reminder goes to those who haven't answered or filed.
4. **The April half** hears from us from April 14, 2027. That leaves them a month.
5. **The comparison.** From April 12, 2027, and before the first April message, we record who has
   filed, from the newest IRS files. Those have to be from March 15, 2027 or later. "Filed" means
   either file shows a return for a later year than it did on the day of the split. A final return
   from a group that has closed counts too.
6. **The answer.** We compare the share that filed in each half, with a 95% interval for the
   difference ([Newcombe's method](https://pubmed.ncbi.nlm.nih.gov/9595617/)). If the whole
   interval is above zero, the messages helped. If it includes zero, the test can't tell.
7. **Publishing.** The result goes in [`results/`](../results), whatever it shows.

Every group counts in the half it was drawn into, even if its message bounced or never went out.
Dropping those would make the messages look better than they are.

## How many groups it takes

By the end of the year, about 20% have filed on their own. By mid-April far fewer have, because many
wait for the deadline: 8.4% of single groups by the list of April 1, 2025, and 7.2% a year later
([month by month](../results/2026-12-29-pace.md)). So the plan counts on 8%.

| To notice a rise from 8% to | Groups in each half |
|---:|---:|
| 13% | 589 |
| 16% | 258 |
| 18% | 177 |
| 23% | 91 |

These give an 80% chance of noticing a rise that's really there.

**With fewer than 200 groups in all, nobody waits.** A test that small could only show a rise from
8% to about 22%. It would most likely end in "can't tell", after half the groups had lost ten weeks
for it. Everyone would hear in February instead, and we'd publish what happened without claiming
that the messages caused it.

## What the code makes sure of

[`trial.py`](../src/filed_in_time/trial.py) holds the same plan, and
[a test](../tests/test_trial.py) fails if the two disagree.

- The split happens once. The database refuses to change it.
- No single group hears before the split or before February 1. None in the April half hears before
  April 14, or before the result is recorded. Any other message to the same address waits as well.
- Nobody sees a result before April 12. It's recorded once and can't be changed.
- The split has a fingerprint that names no one. It goes in the table below before the first
  message, so anyone can later check that no group was swapped.

## What the test can't show

- **Groups we can't reach.** It only covers groups whose contact we found. And after a first ten in
  random order, the owner checks those with high confidence first. So nearly everyone in the test may
  be a group with a good website, and the result says less about the others. It can't favor the
  messages, though, because the split comes after the checks.
- **The full effect.** Filings take weeks to appear in the IRS files, and some people will wait for
  the deadline whatever we say. A real effect will look smaller in April than it is.
- **What works best.** Both halves get the same message, so it can't compare wordings.

## Running it

Check contacts on the review page's Research tab. This shows how many are ready:

```bash
filed-in-time measure
```

Split them, then copy the fingerprint into the table below and commit it:

```bash
filed-in-time measure --draw
```

From April 12, with fresh IRS files, record the result. Do this before the April messages:

```bash
filed-in-time measure --result
```

## Record

| | |
|---|---|
| Split made | Not yet |
| Groups | |
| Fingerprint | |
| Result | |
