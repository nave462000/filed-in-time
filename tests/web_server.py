"""A small web server on this computer that can be as slow, odd or rude as a test needs."""

from __future__ import annotations

import socket
import ssl
import threading
from collections.abc import Iterable
from pathlib import Path


class WebServer:
    """Sends the raw bytes it's given for each address, one piece after another."""

    def __init__(self, certificate: tuple[Path, Path] | None = None) -> None:
        self.answers: dict[str, Iterable[bytes]] = {}
        """What to send for each address, such as "garden.example/contact"."""
        self.asked: list[str] = []
        """The addresses that were asked for, in order."""
        self._context: ssl.SSLContext | None = None
        if certificate:
            self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self._context.load_cert_chain(*certificate)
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
        try:
            if self._context:
                connection = self._context.wrap_socket(connection, server_side=True)
            with connection:
                request = b""
                while not request.endswith(b"\r\n\r\n"):
                    if not (received := connection.recv(4096)):
                        return
                    request += received
                first, *headers = request.decode("latin-1").splitlines()
                host = next(line[6:] for line in headers if line.lower().startswith("host: "))
                # Through a proxy, the first line has the whole address.
                path = first.split()[1].removeprefix(f"http://{host}")
                self.asked.append(host + path)
                for piece in self.answers.get(host + path, [b"HTTP/1.1 404 Not Found\r\n\r\n"]):
                    connection.sendall(piece)
        except OSError:
            pass  # The other side has hung up.

    def close(self) -> None:
        self._socket.close()


def page(html: str | bytes = "", kind: str = "text/html") -> list[bytes]:
    """An ordinary answer."""
    body = html.encode() if isinstance(html, str) else html
    head = f"HTTP/1.1 200 OK\r\nContent-Type: {kind}\r\nContent-Length: {len(body)}\r\n\r\n"
    return [head.encode() + body]


def sent_on(to: str) -> list[bytes]:
    return [f"HTTP/1.1 302 Found\r\nLocation: {to}\r\nContent-Length: 0\r\n\r\n".encode()]
