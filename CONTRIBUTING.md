# Contributing

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). Fork the repository, and run
the checks in the README under [Working on it](README.md#working-on-it) before you push.

## Titles

`type(area): what it does`, as in [Conventional Commits](https://www.conventionalcommits.org/). For
example: `fix(screening): leave out charities California calls delinquent`. The area is optional,
and it's written in lowercase, with hyphens.

- **Types:** `feat` (something new for whoever uses this), `fix` (a bug), `docs` (words only),
  `test` (tests only), `ci` (the automatic checks), `refactor`, `perf`, `build` or `chore`.
- Write an instruction. The whole title has at most 72 characters, and no full stop. Add `!` before
  the colon if it breaks something people rely on.
- If the work isn't finished, open a draft pull request instead of writing "WIP".
- Name the branch the same way: `fix/late-replies`.

[A check](.github/workflows/pr-title.yml) reads the title of every pull request.

## Descriptions

Say what changed and why, how you tested it, what you didn't test, and what could go wrong. The
[template](.github/pull_request_template.md) asks for each.

## Size

One pull request, one reason. If the title needs "and", split it. Aim for fewer than 400 changed
lines, not counting data and generated files.

## Checks

Formatting, code style, types and all tests have to pass, on Python 3.11 and 3.14. Never skip a
check that fails. If the check itself is broken, fix it in a pull request of its own.

Use made-up groups, people and addresses in tests and examples. This repository is public, and the
IRS files hold officers' names and home addresses. [A test](tests/test_public_repository.py) only
accepts tax IDs that start with 00, addresses that end in `.example`, and phone numbers like
555-0100.

## Reviews

The more could go wrong, the closer the look:

| Risk | What | Who reviews it |
|---|---|---|
| Low | Typos and guides, but not what messages say | The author, by reading the change again |
| Normal | Features and fixes | Also someone who hasn't seen the work |
| High | Sending, approval, who gets a message and what it says, private details, and any number we publish | Also a second person, who tries to break it. There has to be a tested way to undo it |

Before you fix a bug, write a test that fails because of it. Reviewers reproduce each problem they
find, and say which ones have to be fixed. Authors answer every one.
