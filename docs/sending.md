# Sending, and what comes back

**Status: built and tested.** Sending is off until the owner turns it on, and even then it only sends
messages they've approved one by one. How many went out, and what came back, will be published in
[the results](../results), as totals.

## What has to be true before a message goes out

Approval is only the first condition. `send --now` starts by reading the mailbox, and stops if it
can't. Then every one of these is checked again in the moment before each message leaves
([the code](../src/filed_in_time/sending.py), [the tests](../tests/test_sending.py)):

| | |
|---|---|
| It's approved | For this exact text and address, and it still passes [every check](review.md#what-approval-means) |
| It's signed | With the owner's own name and postal address |
| Its contact holds up | For a single group, the owner has to have [checked it](review.md#checking-contacts) against its sources |
| It hasn't gone out | One message to an organization, and at most one reminder, three weeks later or more |
| Nobody has acted against it | The group or head office isn't on [any of the lists](screening.md) of barred, sanctioned or revoked organizations, and the message names no chapter that is. We've looked for newer lists in the last 45 days. And the owner has searched for charges and lawsuits, and hasn't left it out |
| They haven't answered | Any reply ends our outreach, by email or otherwise. One that looks automatic counts too, until the owner has read it |
| Nothing from them is unread | An unread email also holds back any other message to the same address, such as one about a second group |
| They haven't asked us to stop | That covers the organization, whoever asked and every address we've used for it. So does being unhappy with us, once the owner has marked a reply that way |
| Every email is accounted for | One that can't be matched to an organization holds everything back until the owner has looked at it |
| The address works | One that bounces, or that the mail server says doesn't exist, isn't tried again unless the owner says it works after all |
| It's still true | Every group in the message has to stand the same way in the newest IRS files, with the same deadline. An email about chapters also waits if their head office may lose its own status before they do. Neither those files nor the message can be more than 45 days old |
| It isn't too late | The first deadline it mentions is still ahead |
| The test allows it | Single groups hear from us only when [the test plan](test-plan.md) says so |
| Not too many have failed | If 3 or more messages don't arrive, and that's over 1 in 20, everything stops until the owner has looked |

An answer to someone who wrote to us is a different thing. It needs approval like the rest, can only
go to the address that wrote, and never goes to someone who asked us to stop.

**If the connection breaks mid-send**, nobody can know whether that message went out. So it's marked
before it leaves, and never sent again on its own. If a copy turns up in the Sent folder, that
settles it, whatever the owner thought. If not, the review page asks. The database itself refuses to
record a second send of the same draft.

**If the mail server turns something down**, only a clear "no such address" counts against the
person. Anything else, such as a limit or a wrong setting, is probably our problem, so the run stops
there.

## Setting it up

It uses ordinary SMTP and IMAP, so most providers work. What you need:

1. **A mailbox used only for this.** Everyone you write to will see its address, and the program
   reads everything that arrives in it, in every folder. People ask to stop from other addresses and
   in new threads, so no search could be trusted to find them all.
2. **A name and postal address you're happy to put on every message.** A
   [registered PO box counts](https://www.law.cornell.edu/cfr/text/16/316.2). The review page asks
   for these.
3. **A password that mail programs can use.** With Gmail, that's an
   [app password](https://support.google.com/mail/answer/185833). Microsoft is
   [phasing passwords out](https://techcommunity.microsoft.com/blog/Exchange/updated-exchange-online-smtp-auth-basic-authentication-deprecation-timeline/4489835),
   so its mailboxes may not work.

If the address is on your own domain, set up SPF, DKIM and DMARC with your provider first. Without
them, many messages will land in spam.

Then create `data/mail.toml`, which git ignores:

```toml
from_address = "hello@project.example"
smtp_host = "smtp.project.example"
smtp_port = 465          # or 587. Both are encrypted, and nothing else is accepted
user = "hello@project.example"
imap_host = "imap.project.example"
daily_limit = 20
enabled = false          # change to true when you're ready to send
```

With Gmail, `from_address` and `user` are both your Gmail address, and
[the servers](https://developers.google.com/workspace/gmail/imap/imap-smtp) are `smtp.gmail.com` and
`imap.gmail.com`.

The password doesn't go in there. The program asks for it, or reads it from
`FILED_IN_TIME_MAIL_PASSWORD`. A name or address that could pass for the IRS or another government
office is refused.

If the mailbox lists a folder that can't be opened, such as one a colleague shares, the program stops
and names it. When no email to you can end up there, add `skip_folders = ["Its name"]`.

## Trying it on yourself first

Send yourself one message before anyone else gets one. It shows whether your provider takes these
settings, and whether a "stop" comes through. This uses a folder of its own, so your real records
stay as they are:

```bash
mkdir data/rehearsal && cp data/*.toml data/rehearsal/ && ln -s ../irs ../lists data/rehearsal/
```

In `data/rehearsal/parents.toml`, keep one parent and put your own address in it. In
`data/rehearsal/mail.toml`, set `enabled = true`. Then draft the message, approve it, and send it:

```bash
filed-in-time --data-dir data/rehearsal parents --draft
```

```bash
filed-in-time --data-dir data/rehearsal review
```

```bash
filed-in-time --data-dir data/rehearsal send --now
```

Answer it with "stop". This should say that someone asked you to stop:

```bash
filed-in-time --data-dir data/rehearsal replies
```

Afterwards, delete both emails from the mailbox for good, its trash included. Otherwise the real run
could take your "stop" for theirs.

## Sending

```bash
filed-in-time fetch
```

```bash
filed-in-time send
```

The second command only looks. It lists what can go out and why anything else has to wait. This one
sends, half a minute apart, up to the daily limit:

```bash
filed-in-time send --now
```

Messages for a web form are for you to paste in and send. Then press "I've sent this myself" on the
review page. Otherwise the program would think it's still to go.

**If a message has to wait because its facts have changed,** `--draft` writes it again from the newest
files. Add `--replace` to do that even for ones you've edited or approved, which then need your
approval again.

After three weeks, this drafts one reminder to each parent organization that hasn't answered.
`research --remind` does the same for single groups. You approve reminders like everything else:

```bash
filed-in-time parents --remind
```

## Reading replies

```bash
filed-in-time replies
```

This reads whatever is new in the mailbox, spam and archive included, without changing anything
there. Fixed rules handle what's clear. A message that says "stop", in any of the usual ways, takes
effect at once, wherever in the email it's typed. So does the Unsubscribe button of a mail program,
and a failed delivery. No model and no person is needed for any of these, and when in doubt the rule
stops writing.

Everything then waits on the review page under Replies, except an email that says "stop" and nothing
else. There you say what it is, pick texts for an answer, and approve the result like any other
draft. If the rule mistook something for a request to stop, such as a line about some mailing list,
saying what it really is lifts the stop. Claude can never do that.

If the program can't tell who an email is about, or can't read it at all, it asks you, and nothing
goes out until you've said. Ads can be ticked and set aside together. Attachments other than text are
named but not opened, so look at those in your mail program. If someone calls, or answers a web form,
record that on the page of the message they got.

Claude can do the first pass:

```bash
filed-in-time replies --ask-claude
```

It sees one reply at a time, without the copy of our message or the address it came from. From fixed
lists, it picks what kind of reply it is and which texts fit. It has no tools. It also writes a short
summary for the owner, which never goes into a message. That should cost a cent or two for each
reply, and `--budget` caps it. Anthropic keeps requests to this model for 30 days.

## What an answer can say

Answers are put together from
[twelve short texts](../src/filed_in_time/reviewed_answers.toml) and the
[filing steps](../src/filed_in_time/filing_instructions.txt). Each says which irs.gov pages it was
checked against, and a test fails if the wording changes without a new check. When someone asks
something no text covers, the draft has a gap in it, and can't be approved until the owner fills it.

`filed-in-time replies --totals` prints how many replies there were of each kind, and names no one.

## How it's been tested

- The tests run the real commands against [small encrypted mail servers](../tests/mail_servers.py),
  through the same mail code that would talk to a provider.
- Three times, a separate Claude agent was asked to break the rules above. The first found 18 ways,
  the second round 14 and the third 9, rarer each time. Each is fixed and has a test. There may well
  be more, so start with a few messages and look at what happens.
- It has read a mailbox on a real mail server, [Dovecot](https://dovecot.org). It hasn't been tried
  with a mail provider yet.
