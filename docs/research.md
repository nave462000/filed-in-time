# Finding a current contact

The IRS files give each group's name, town and EIN, but the people and addresses in them are often
years old. `filed-in-time research` looks for a way to reach whoever runs the group today.

**Status: built and tested against a stand-in for the API. It hasn't been run for real yet, so
there are no results.** The plan is 100 random California groups, with 30 of the results checked by
hand. The contact rate, the wrong-group matches and the cost per group will be published here,
whatever they are.

## One bounded call for each group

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

## What comes back

The answer has a [fixed format](../src/filed_in_time/research.py):

- **Is this the same group?** Small groups share names, so a page has to match on town, EIN or
  something else that ties it to this one.
- **Is it still active?** That takes something dated in the last two years.
- **How can it be reached?** Preferably at an address for the group or a role in it. People-search
  sites are off limits, and so are private details the group hasn't published itself.

Every claim carries the page's address and an exact quote. "Not found" is a good answer, and the
instructions say so.

## Checking it

1. **Plain code opens every cited page** and looks for the exact quote, and for the email address
   or phone number itself. It only visits public websites, since the addresses come from a model
   that has been reading untrusted pages.
2. **A person reads the sources** before anyone is contacted. The first 30 are also a test of the
   research itself.

A contact counts as usable only if it's tied to the same group, the group shows a dated sign of
life, and confidence is high or medium.

## Spending

Every call is logged with its exact cost, including calls that fail. A new one starts only if the
total ever spent, plus a dollar in reserve for each call in progress, stays within `--budget`. The
code refuses a budget over $50 without the owner's go-ahead.

## Running it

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

```bash
filed-in-time research --totals
```

The last command prints totals that name no one. Everything else stays in the private database.

[The test of whether messages help](test-plan.md) needs at least 200 groups whose contact someone
has checked by hand, so it needs far more than 100 researched. A bigger `--sample` adds random groups
to the ones already drawn.

Anthropic keeps requests to this model for 30 days. If a safety check declines a request, another
Claude model answers it.
