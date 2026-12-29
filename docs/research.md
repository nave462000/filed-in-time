# Finding a current contact

The IRS files give each group's name, town and EIN, but the people and addresses in them are often
years old. There are two ways to look for whoever runs a group today:

| | The group's own website | Claude |
|---|---|---|
| Command | `filed-in-time websites` | `filed-in-time research` |
| Works for | The one group in five that gave the IRS a website | Any group |
| Costs | Nothing | Money for each group, within a budget |
| How it looks | Plain code reads the site | A Claude model searches the web |
| Status | Run on 4,615 sites: 596 contacts | Built, not yet run |

Both write their answers in [one format](../src/filed_in_time/research.py), with the page and an
exact quote behind every claim. And both only produce leads: **a person checks each contact against
its sources before anyone is written to.**

## The free way: the group's own website

Small groups can give the IRS their web address with each e-Postcard. Of the 22,298 single groups
with the May 17, 2027 deadline, 4,637 gave one of their own. Many of those addresses are dead by
now, and some have been bought by strangers, so the code has to be hard to please. A contact counts
only if the site:

- **Shows the group's whole name.** Spelling may differ, so "SeaGlass" matches "SEA GLASS". A domain
  name alone isn't enough, because a parked page shows that too.
- **Doesn't point to another state.** If it mentions the group's town, state or EIN, good. If the
  only place it mentions is in another state, it may be someone with the same name.
- **Has something dated in the last two years**, such as an event, a post or an edit in the site's
  own list of its pages. A copyright year doesn't count, because most sites raise it by themselves.
- **Gives a way to write to the group.** An email address has to be at the group's own domain or at
  a mail provider such as Gmail. Others tend to belong to a web designer or a partner. If there's
  no address, a contact form will do.

### What it leaves alone

- Sites whose `robots.txt` asks programs to stay away, and any page it closes to them.
- Addresses a site hides from programs, and sites that say they don't want email from strangers.
- Facebook and other networks that only show their pages to people who sign in.
- A site that several groups gave, because it belongs to none of them.

It opens at most six pages of a site, with a second or more between them, and reads each site once.

### How it did

On December 29, 2026 it read the sites of 4,615 groups and found a contact for 596 of them, or 13%:
487 email addresses and 109 forms. For most of the others, the site no longer opens or no longer
shows the group's name. Claude checked a random 40 of the contacts page by page. In 37 it was the
right group with a contact that should work, and none was clearly the wrong group
([all the numbers](../results/2026-12-29-websites.md)).

## The paid way: one bounded call to Claude

**Built and tested against a stand-in for the API. It hasn't been run for real yet, so there are no
results.** The plan is 100 random California groups, with 30 of the results checked by hand. The
contact rate, the wrong-group matches and the cost per group will be published here, whatever they
are.

Each group gets one call to Claude Opus 5.6 through the
[Claude API](https://platform.claude.com/docs/en/home). The call can use:

| | At most |
|---|---:|
| Web searches | 4 |
| Page views | 4, of about 10,000 tokens each |
| Output | 16,000 tokens, including its reasoning |

Searching and reading pages are the only tools it has. It can't send anything, and nothing it
writes goes into a message: the wording of messages is [fixed](parents.md#drafting).

Claude is told the group's name, town, EIN, category and the website it gave the IRS. It's never
given an officer's name. The IRS's second name line is sent only for chapters, where it says which
chapter it is, because for other groups it can hold a member's name.

It answers three questions:

- **Is this the same group?** Small groups share names, so a page has to match on town, EIN or
  something else that ties it to this one.
- **Is it still active?** That takes something dated in the last two years.
- **How can it be reached?** Preferably at an address for the group or a role in it. People-search
  sites are off limits, and so are private details the group hasn't published itself.

"Not found" is a good answer, and the instructions say so. Plain code then opens every cited page
and looks for the exact quote, and for the email address or phone number itself. It only visits
public websites, since the addresses come from a model that has been reading untrusted pages.

**Spending.** Every call is logged with its exact cost, including calls that fail. A new one starts
only if the total ever spent, plus a dollar in reserve for each call in progress, stays within
`--budget`. The code refuses a budget over $50 without the owner's go-ahead.

Anthropic keeps requests to this model for 30 days. If a safety check declines a request, another
Claude model answers it.

## Running it

Start with the free way. It takes about half an hour, and you can stop it and go on later:

```bash
filed-in-time websites
```

Then check the contacts on the Research tab. Each source opens at the quote, and saving one check
brings up the next:

```bash
filed-in-time review
```

For the paid way, install one more package and sign in:

```bash
pip install ".[research]"
```

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

Try three groups first and look at what they cost:

```bash
filed-in-time research --limit 3 --budget 5
```

Then run the rest. It picks up where it left off:

```bash
filed-in-time research --budget 40
```

Add `--totals` to either command for totals that name no one. Everything else stays in the private
database.

The two never overlap. The free way skips the groups drawn for Claude, so they stay a fair sample,
and Claude is never asked about a group whose website already gave a contact.

[The test of whether messages help](test-plan.md) needs at least 200 groups whose contact someone
has checked by hand.
