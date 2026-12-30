# Reviewing drafts

`filed-in-time review` opens a page on your own computer. It shows each draft beside the evidence
for it, and you approve, edit or reject it. Nothing can be sent from it. [Sending](sending.md) is a
separate command, and it's off by default.

![A draft beside its evidence. Everything shown is made up.](images/review-page.png)

## What approval means

Approval covers one exact text to one exact address. It's stored as a fingerprint of both, so
changing a single character of either cancels it, and changing it back doesn't bring it back.
Nobody has to remember to cancel anything, and it holds even if someone edits the database directly.

[`Store.approved()`](../src/filed_in_time/store.py) is the only place sending code may get messages
from. It returns a draft only if all of these hold:

- the owner's latest decision on it was to approve
- that decision was about this exact text and address
- it still passes [every check](../src/filed_in_time/messages.py): who we are, that we aren't the
  IRS, the date of the data, how to opt out, reviewed filing instructions word for word, links only
  to irs.gov and this project, no blanks left, no requests for money, logins or documents

So if the IRS changes its rules and the filing instructions are updated, every earlier approval
stops counting. [The tests](../tests/test_store.py) cover each of these.

Decisions are only ever added. The database refuses to change or delete one. New drafts never
replace one the owner has edited or decided on, unless the owner adds `--replace`. A message that
has gone out can't be changed at all.

## Where the drafts come from

```bash
filed-in-time parents --draft
```

```bash
filed-in-time research --draft
```

```bash
filed-in-time review
```

The first writes to [parent organizations](parents.md). Before you can approve one of those, the page
asks you to search for charges and lawsuits against them. The second writes to groups whose
[contact](research.md) you've checked. The page asks once for the sender's name and postal address. They go
at the end of every message, and nothing can be approved without them.

The Replies tab holds [what comes back](sending.md#reading-replies).

## Checking contacts

The Research tab lists every contact the research found. A single group gets no draft, and no
message, until you've confirmed its contact there. For each one:

1. Open the sources under each question. In most browsers, each opens at the quote and marks it.
2. Say whether they show the same group, and whether the contact would reach someone who runs it
   today. "Unsure" is a fine answer, and it leaves the group out.
3. Follow the two links that search for charges, lawsuits, fraud or a government action, and say what
   you found. If you're not sure, the group is left out. [Official lists](screening.md) have been
   checked already, and the page says so if the group is on one.
4. Save. The next one comes up by itself. The first ten are a random mix, and after those the ones
   with high confidence come first. If you leave one without saving, it comes back at the end. From
   the tenth on, the page tells you how long a check takes you. That stays on your computer, like
   everything else.

"High confidence" means that the site shows the group's town or tax ID, and that the address is on
its own domain or names an officer. It doesn't mean that the site is still theirs, so those need the
same look.

A few in a hundred are wrong, so do look. Most come from sites that aren't the group's any more, and
these are the usual traps:

- **Somebody else has the old address now.** They may even keep the name, and fill the site with
  articles about its topic.
- **It's a namesake**, in another country for example. The result says so when a site doesn't show the
  group's town.
- **The recent date is an ad.** Some abandoned sites have been broken into, and look updated because
  they advertise casinos.

## Updating

Stop the page with Ctrl-C, and run this in the project's folder:

```bash
git pull --ff-only && pip install . && filed-in-time review
```

Your checks and decisions are in the `data` folder, and an update doesn't touch them.

## Keeping it private

The page shows contact details, so it's closed to everything but this computer:

- It listens only on 127.0.0.1, and only answers under that name, so another website can't point
  its own name at it.
- Every change needs a token that only the page itself has, so another website can't press Approve.
- All text is escaped and scripts are blocked. Much of what's shown came from the web.
- It keeps no log.
