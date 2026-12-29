"""Lay the made-up fixture files out the way `filed-in-time fetch` stores the real ones."""

from __future__ import annotations

import datetime as dt
import shutil
import socket
import subprocess
import time
import urllib.request
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from made_up import write_lists
from mail_servers import ImapServer, SmtpServer

from filed_in_time import sources

SENT_AT = "2027-01-05T17:00:00+00:00"
FIXTURES = Path(__file__).parent / "fixtures"
CANARY = "CANARY"
"""Marks every made-up officer name and street address. It must never leave the IRS files."""


@pytest.fixture(autouse=True)
def california(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Run as if on a computer in California, where the UTC date changes in the afternoon."""
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test connects to anything but a server that it started itself.

    As far as the program can tell, every made-up website is somewhere on the internet.
    """
    connect, look_up = socket.create_connection, socket.getaddrinfo

    def only_here(address: tuple[str, int], *args: Any, **options: Any) -> socket.socket:
        if address[0] not in ("localhost", "127.0.0.1"):
            raise OSError(f"no test should connect to {address[0]}")
        return connect(address, *args, **options)

    def made_up(host: str, *args: Any, **options: Any) -> Any:
        host.encode("idna")  # The first thing that a real look-up does. Some names can't be.
        is_here = host in ("localhost", "127.0.0.1")
        return look_up(host if is_here else "203.0.114.7", *args, **options)

    monkeypatch.setattr(socket, "create_connection", only_here)
    monkeypatch.setattr(socket, "getaddrinfo", made_up)
    monkeypatch.setattr(urllib.request, "getproxies", dict)


@pytest.fixture(scope="session")
def certificate(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """A certificate for "localhost" and "garden.example", made for this run."""
    folder = tmp_path_factory.mktemp("certificate")
    paths = folder / "certificate.pem", folder / "key.pem"
    command = [
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
        "-subj", "/CN=localhost",
        "-addext", "subjectAltName=DNS:localhost,DNS:garden.example",
        "-out", str(paths[0]), "-keyout", str(paths[1]),
    ]  # fmt: skip
    try:
        subprocess.run(command, check=True, capture_output=True)  # noqa: S603
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("this needs openssl to make a certificate")
    return paths


class MailServers(NamedTuple):
    smtp: SmtpServer
    imap: ImapServer


@pytest.fixture
def servers(
    certificate: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> Iterator[MailServers]:
    """Mail servers at "localhost", on the usual ports as far as the program can tell."""
    running = MailServers(SmtpServer(*certificate), ImapServer(*certificate))
    ports = {465: running.smtp.port, 587: running.smtp.port, 993: running.imap.port}
    connect = socket.create_connection

    def redirected(address: tuple[str, int], *args: Any, **options: Any) -> socket.socket:
        host, port = address
        return connect((host, ports.get(port, port)), *args, **options)

    monkeypatch.setattr(socket, "create_connection", redirected)
    monkeypatch.setenv("SSL_CERT_FILE", str(certificate[0]))
    yield running
    running.smtp.close()
    running.imap.close()


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> dt.date:
    """Stop the clock on January 5, 2027, so no test depends on the day it runs."""
    today = dt.datetime.fromisoformat(SENT_AT).date()
    an_hour_later = dt.datetime.fromisoformat(SENT_AT) + dt.timedelta(hours=1)
    monkeypatch.setattr("filed_in_time.store._now", lambda: SENT_AT)
    monkeypatch.setattr("filed_in_time.sending._now", lambda: an_hour_later)
    monkeypatch.setattr("filed_in_time.cli._today", lambda: today)
    return today


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """A data folder holding one version of each file."""
    data = tmp_path / "data"
    _zipped("epostcards.txt", sources.EPOSTCARDS, "2026-12-24", data)
    _zipped("revocations.txt", sources.REVOCATIONS, "2026-12-08", data)
    _copied("archived-list.csv", sources.ACTIVE_LIST_JANUARY_2026, "2026-01-01", data)
    _copied("active-list.csv", sources.ACTIVE_LIST[0], "2026-12-07", data)
    for region in sources.ACTIVE_LIST[1:]:
        target = _place(region, "2026-12-07", data)
        header = (FIXTURES / "active-list.csv").read_text("latin-1").splitlines()[0]
        target.write_text(header + "\n", "latin-1")
    write_lists(data, barred={1: "Suspended", 2: "Cease and Desist Order"})
    return data


def _place(source: sources.Source, published: str, data: Path) -> Path:
    target = data / "irs" / source.name / published / source.filename
    target.parent.mkdir(parents=True)
    return target


def _zipped(fixture: str, source: sources.Source, published: str, data: Path) -> None:
    with zipfile.ZipFile(_place(source, published, data), "w") as archive:
        archive.write(FIXTURES / fixture, fixture)


def _copied(fixture: str, source: sources.Source, published: str, data: Path) -> None:
    shutil.copy(FIXTURES / fixture, _place(source, published, data))
