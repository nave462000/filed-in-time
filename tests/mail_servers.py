"""A small SMTP server and a small IMAP server on this computer, encrypted like real ones.

The program talks to them with Python's own smtplib and imaplib. Stand-ins for those hid real bugs
twice: a mailbox that couldn't be opened looked empty, and half of a split answer went missing.
"""

from __future__ import annotations

import datetime as dt
import re
import socket
import ssl
import threading
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

LOGIN = b"hello@project.example"


class _Server:
    starts_in_the_open = False
    """Whether a client connects without encryption, and has to ask for it (port 587)."""

    def __init__(self, certificate: Path, key: Path) -> None:
        self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._context.load_cert_chain(certificate, key)
        self._socket = socket.create_server(("127.0.0.1", 0))
        self.port: int = self._socket.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                connection, _ = self._socket.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _serve(self, connection: socket.socket) -> None:
        # Send every line at once. Otherwise each short answer would wait 40 ms for the one before.
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            if self.starts_in_the_open:
                self.agree_to_encrypt(connection)
            with self._context.wrap_socket(connection, server_side=True) as secure:
                self.talk(secure, secure.makefile("rb"))
        except (OSError, ValueError):
            pass

    def agree_to_encrypt(self, connection: socket.socket) -> None:
        raise NotImplementedError

    def talk(self, client: ssl.SSLSocket, lines: BinaryIO) -> None:
        raise NotImplementedError

    def close(self) -> None:
        self._socket.close()


class SmtpServer(_Server):
    """Keeps what it's given. `at_recipient` and `after_message` can answer something else than 250.

    An answer of b"" breaks the connection. So does any answer other than 250 after a message.
    """

    def __init__(self, certificate: Path, key: Path) -> None:
        self.delivered: list[tuple[str, bytes]] = []
        self.seen_in_the_open = b""
        """What anyone on the network could have read."""
        self.at_recipient: Callable[[str], bytes] = lambda address: b"250 ok"
        self.after_message: Callable[[str], bytes] = lambda address: b"250 2.0.0 queued"
        super().__init__(certificate, key)

    def agree_to_encrypt(self, connection: socket.socket) -> None:
        connection.sendall(b"220 localhost ESMTP\r\n")
        while b"STARTTLS" not in (line := connection.recv(1_000)):
            self.seen_in_the_open += line
            connection.sendall(b"250-localhost\r\n250 STARTTLS\r\n")
        connection.sendall(b"220 go ahead\r\n")

    def talk(self, client: ssl.SSLSocket, lines: BinaryIO) -> None:
        if not self.starts_in_the_open:
            client.sendall(b"220 localhost ESMTP\r\n")
        address = ""
        while line := lines.readline():
            command = line.strip().upper()
            if command.startswith(b"EHLO"):
                client.sendall(b"250-localhost\r\n250 AUTH PLAIN LOGIN\r\n")
            elif command.startswith(b"AUTH"):
                client.sendall(b"235 ok\r\n")
            elif command.startswith(b"RCPT"):
                address = line.decode("utf-8", "replace").split("<", 1)[1].split(">", 1)[0]
                client.sendall(self.at_recipient(address) + b"\r\n")
            elif command == b"DATA":
                client.sendall(b"354 go\r\n")
                text = b""
                while (part := lines.readline()) != b".\r\n":
                    text += part.removeprefix(b".") if part.startswith(b"..") else part
                self.delivered.append((address, text))
                answer = self.after_message(address)
                client.sendall(answer + b"\r\n" if answer.startswith(b"250 ") else answer)
                if not answer.startswith(b"250 "):
                    return
            else:
                client.sendall(b"250 ok\r\n")


class ImapServer(_Server):
    """Holds folders of emails, each with the moment it arrived by the server's own clock."""

    def __init__(self, certificate: Path, key: Path) -> None:
        self.folders: dict[str, list[tuple[dt.datetime, bytes]]] = {"INBOX": []}
        self.flags: dict[str, str] = {}
        self.withheld: set[int] = set()
        """Emails of the inbox it answers NO for."""
        self.hangs_up_at: dict[int, int] = {}
        """Emails of the inbox that make it close the connection, and how many times."""
        self.interrupts = False
        """Whether news about another email comes before each one, as when a phone opens it."""
        self.refuses = ""
        self.closed: set[str] = set()
        """Folders it lists but won't open."""
        self.numbering: int | None = 1
        """Changes if the server starts to number emails anew. Some servers don't say."""
        self.log: list[str] = []
        super().__init__(certificate, key)

    def put(self, raw: bytes, when: dt.datetime, folder: str = "INBOX", flag: str = "") -> None:
        self.folders.setdefault(folder, []).append((when, raw))
        self.flags[folder] = flag

    def talk(self, client: ssl.SSLSocket, lines: BinaryIO) -> None:
        client.sendall(b"* OK IMAP4rev1 ready\r\n")
        folder: list[tuple[dt.datetime, bytes]] = []
        while line := lines.readline():
            tag, _, command = line.decode("ascii").strip().partition(" ")
            self.log.append(command)
            name = command.split()[1 if command.startswith("UID") else 0].upper()
            if name == self.refuses:
                client.sendall(f"{tag} NO not now\r\n".encode())
                continue
            if name == "CAPABILITY":
                client.sendall(b"* CAPABILITY IMAP4rev1\r\n")
            elif name == "LIST":
                for key in self.folders:
                    listed = f'* LIST (\\HasNoChildren {self.flags.get(key, "")}) "/" "{key}"\r\n'
                    client.sendall(listed.encode())
            elif name in ("SELECT", "EXAMINE"):
                opened = command.split(" ", 1)[1].strip('"')
                if opened in self.closed:
                    client.sendall(f"{tag} NO permission denied\r\n".encode())
                    continue
                folder = self.folders[opened]
                client.sendall(f"* {len(folder)} EXISTS\r\n".encode())
                if self.numbering is not None:
                    client.sendall(f"* OK [UIDVALIDITY {self.numbering}] ok\r\n".encode())
            elif name == "SEARCH":
                since = dt.datetime.strptime(command.split()[-1], "%d-%b-%Y").date()  # noqa: DTZ007
                # "7:*" means from 7 to the last one or, if that has a lower number, the reverse.
                first = min(int(command.split()[3].removesuffix(":*")), len(folder))
                hits = [
                    number
                    for number, (when, _) in enumerate(folder, 1)
                    if when.date() >= since and number >= first
                ]
                hits.reverse()  # A server may use any order, and split its answer.
                for start in range(0, max(1, len(hits)), 2):
                    some = " ".join(map(str, hits[start : start + 2]))
                    client.sendall(f"* SEARCH {some}".rstrip().encode() + b"\r\n")
            elif name == "FETCH":
                number = int(command.split()[2])
                if folder is self.folders["INBOX"] and self.hangs_up_at.get(number):
                    self.hangs_up_at[number] -= 1
                    return
                if folder is self.folders["INBOX"] and number in self.withheld:
                    client.sendall(f"{tag} NO can't read it\r\n".encode())
                    continue
                if self.interrupts:
                    client.sendall(b"* 99 FETCH (UID 99 FLAGS (\\Seen))\r\n")
                size = re.search(r"<0\.(\d+)>", command)
                raw = folder[number - 1][1][: int(size[1]) if size else None]
                head = f"* {number} FETCH (UID {number} BODY[]<0> {{{len(raw)}}}\r\n"
                client.sendall(head.encode() + raw + b")\r\n")
            elif name == "LOGOUT":
                client.sendall(f"* BYE\r\n{tag} OK bye\r\n".encode())
                return
            client.sendall(f"{tag} OK done\r\n".encode())
