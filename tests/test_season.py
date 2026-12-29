"""A whole season in miniature, through the real commands: from the split in January to the last
message in April. Only the clock, the mail server and the pause between messages are stand-ins.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from pathlib import Path

import pytest
from fake_claude import ANSWER
from made_up import DECEMBER_2023, group, write_irs_files
from test_cli_mail import FakeServer, mailbox
from test_mail import TOML
from test_outreach import SENDER, run
from test_replies import email
from test_research import TARGET

from filed_in_time import mail
from filed_in_time.deadlines import Month
from filed_in_time.store import Half, HandCheck, open_store

GROUPS = range(1, 211)


class Season:
    """Moves the clock, publishes IRS files and remembers who has heard from us."""

    def __init__(self, data: Path, patch: pytest.MonkeyPatch, said: pytest.CaptureFixture[str]):
        self.data, self.patch, self.said = data, patch, said
        self.server = FakeServer()
        self.heard: Counter[str] = Counter()
        patch.setattr(mail, "SmtpMailer", self.server)
        patch.setenv(mail.PASSWORD_VARIABLE, "secret")
        patch.setattr("filed_in_time.sending._GAP", 0)

    def on(self, month: int, day: int) -> None:
        today = dt.date(2027, month, day)
        self.patch.setattr("filed_in_time.cli._today", lambda: today)
        self.patch.setattr("filed_in_time.store._now", lambda: f"{today}T17:00:00+00:00")

    def publish(self, day: str, filed: set[int]) -> None:
        last_filed = {n: Month(2026, 12) if n in filed else DECEMBER_2023 for n in GROUPS}
        write_irs_files(
            self.data, now=list(map(group, GROUPS)), last_filed=last_filed, published=(day, day)
        )

    def run(self, *command: str) -> str:
        self.said.readouterr()
        run(self.data, *command)
        return self.said.readouterr().out

    def approve_everything(self) -> None:
        with open_store(self.data) as store:
            for draft in store.drafts():
                if store.decision(draft) is None:
                    store.approve(draft.key, draft.fingerprint)

    def send(self) -> set[int]:
        """Send all that may go. Returns the numbers of the groups that heard."""
        self.server.emails = []
        self.run("send", "--now")
        reached = [str(message["To"]) for message in self.server.emails]
        self.heard.update(reached)
        return {int(address.removeprefix("c").partition("@")[0]) for address in reached}


@pytest.fixture
def season(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Season:
    """210 researched groups, each with its contact checked by hand."""
    (tmp_path / "sender.toml").write_text(SENDER)
    settings = 'imap_host = "imap.x.example"\nenabled = true\ndaily_limit = 500\n'
    (tmp_path / "mail.toml").write_text(TOML + settings)
    with open_store(tmp_path) as store:
        for number in GROUPS:
            target = TARGET._replace(ein=f"{number:09d}", name=f"EXAMPLE GROUP {number}")
            contact = {**ANSWER["contact"], "value": f"c{number}@x.example"}
            store.save_sample([target])
            checks = {"claims": ["found on the page"] * 3, "contact": "found on the page"}
            store.save_finding(target, {**ANSWER, "contact": contact}, checks)
            store.save_hand_check(target.ein, HandCheck("yes", "yes", "", dt.date(2027, 1, 20)))
    return Season(tmp_path, monkeypatch, capsys)


def test_a_whole_season(season: Season) -> None:
    season.publish("2027-01-11", filed=set())
    season.on(1, 28)
    assert "105 hear in February, 105 hear in April" in season.run("measure", "--draw")
    with open_store(season.data) as store:
        halves = {
            half: {int(group.ein) for group in store.drawn() if group.half is half} for half in Half
        }
    february, april = halves[Half.FEBRUARY], halves[Half.APRIL]
    season.run("research", "--draft")
    season.approve_everything()
    assert season.send() == set(), "nobody hears in January"

    # Two groups file on their own before the first message. One of them is in February's half.
    early_birds = {min(february), min(april)}
    season.publish("2027-02-01", filed=early_birds)
    season.on(2, 1)
    told = season.send()
    assert told == february - early_birds
    assert season.send() == set(), "nobody hears twice"

    # One asks us to stop, one asks a question, and the rest of the half gets a reminder.
    stops, asks, *others = sorted(told)
    replies = [
        email("Stop", From=f"c{stops}@x.example", In_Reply_To="", Message_ID="<1@x.example>"),
        email("Who?", From=f"c{asks}@x.example", In_Reply_To="", Message_ID="<2@x.example>"),
    ]
    mailbox(season.patch, *replies)
    assert "1 asked us to stop" in season.run("replies")
    season.publish("2027-02-20", filed=early_birds | set(others[:10]))
    season.on(2, 23)
    season.run("research", "--remind")
    season.approve_everything()
    assert season.send() == set(others[10:]), "not to those who filed, answered or said stop"
    assert max(season.heard.values()) == 2

    # The result is taken before the April half hears.
    filed = early_birds | set(others[:30]) | set(sorted(april)[1:8])
    season.publish("2027-04-09", filed)
    season.on(4, 11)
    with pytest.raises(SystemExit, match="nobody looks before April 12"):
        season.run("measure", "--result")
    season.on(4, 14)
    season.run("research", "--draft", "--replace")
    season.approve_everything()
    assert season.send() == set(), "not before the result is recorded"
    result = season.run("measure", "--result")
    assert "| Told in February | 105 | 31 | 29.5% |" in result
    assert "| Not told yet | 105 | 8 | 7.6% |" in result
    assert "The messages helped." in result
    assert "EXAMPLE GROUP" not in result

    # Then everyone in the April half who still needs to file hears, with fresh facts.
    assert season.send() == april - filed
    assert "as of April 9, 2027" in season.server.emails[0].get_content()
    assert set(season.heard.values()) == {1, 2}
    assert season.run("measure", "--result") == result, "and the result stays what it was"
