"""This repository is public. Check that nothing private has been committed to it."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent

EIN = re.compile(r"(?<![\w.,-])(\d{2})-?\d{7}(?![\w,-])")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]*\w")
PHONE = re.compile(r"(?<![\w-])\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?![\w-])")
SECRET = re.compile(r"sk-ant-[\w-]{8,}|-----BEGIN [A-Z ]*PRIVATE KEY|gh[pousr]_\w{20,}|AKIA\w{16}")

IRS_PHONE = "877-829-5500"
FAKE_EIN_PREFIX = "00"
"""The IRS has never issued an EIN starting with 00, so the made-up ones all do."""

DATA_FILES = {".csv", ".gz", ".db", ".sqlite", ".sqlite3", ".zip", ".parquet", ".jsonl", ".xlsx"}


def committed() -> list[Path]:
    """Everything git tracks, plus new files it would pick up with `git add`."""
    command = ["git", "ls-files", "--cached", "--others", "--exclude-standard"]
    try:
        listing = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True)  # noqa: S603
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [ROOT / name for name in listing.stdout.splitlines() if (ROOT / name).is_file()]


def lines() -> list[tuple[str, str]]:
    found = []
    for path in committed():
        if path.name == "uv.lock" or path.suffix == ".png":
            continue  # Hashes and pixels look like all sorts of things. Look at images yourself.
        for number, line in enumerate(path.read_text("latin-1").splitlines(), 1):
            found.append((f"{path.relative_to(ROOT)}:{number}", line))
    return found


def test_no_data_files_outside_the_fixtures() -> None:
    fixtures = ROOT / "tests" / "fixtures"
    stray = [p for p in committed() if p.suffix in DATA_FILES and fixtures not in p.parents]
    assert not stray


def test_no_real_eins() -> None:
    assert not [
        place
        for place, line in lines()
        for prefix in EIN.findall(line)
        if prefix != FAKE_EIN_PREFIX
    ]


def test_no_email_addresses_or_phone_numbers() -> None:
    allowed_email = re.compile(r".*[@.]example(\.\w+)?")
    assert not [
        place
        for place, line in lines()
        if any(not allowed_email.fullmatch(email) for email in EMAIL.findall(line))
        or any(
            phone != IRS_PHONE and not re.search(r"555.01", phone) for phone in PHONE.findall(line)
        )
    ]


def test_git_ignores_private_files_wherever_they_end_up() -> None:
    """The data folder is made wherever the program runs, which may not be the top folder."""
    private = ["data/sender.toml", "docs/data/x.txt", "src/sender.toml", "a/b/mail.toml"]
    command = ["git", "check-ignore", *private, "docs/x.sqlite3", "parents.toml"]
    try:
        listing = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True)  # noqa: S603
    except (OSError, subprocess.CalledProcessError) as error:
        if "not a git repository" in str(getattr(error, "stderr", "")):
            pytest.skip("not a git checkout")
        raise
    assert len(listing.stdout.splitlines()) == 6


def test_no_secrets() -> None:
    assert not [place for place, line in lines() if SECRET.search(line)]
