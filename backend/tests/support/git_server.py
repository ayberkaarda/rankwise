"""A Git server over plain HTTP that can misbehave, and a second origin that must stay unused."""

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from rankwise.ingest.git import Remote
from tests.support.git_repository import GitRepository

_FLUSH = b"0000"
_DELIMITER = b"0001"


def _line(data: bytes) -> bytes:
    return b"%04x%s" % (len(data) + 4, data)


def _sideband(band: int, data: bytes) -> bytes:
    size = 60_000
    parts = (data[start : start + size] for start in range(0, len(data), size))
    return b"".join(_line(bytes([band]) + part) for part in parts)


class _QuietHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        """Keep the test output readable."""

    def reply(self, body: bytes, content_type: str = "application/octet-stream") -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@contextmanager
def _serve(handler: type[BaseHTTPRequestHandler]) -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@contextmanager
def second_origin(visits: list[str]) -> Iterator[str]:
    """Note the path of every request."""

    class Handler(_QuietHandler):
        def do_GET(self) -> None:
            visits.append(self.path)
            self.reply(b"")

    with _serve(Handler) as url:
        yield url


@contextmanager
def git_server(
    repository: GitRepository,
    *,
    pack_uri: str | None = None,
    messages: bytes = b"",
    broken: bool = False,
) -> Iterator[str]:
    """Serve the head commit with protocol version 2, whatever version the client asks for.

    `pack_uri` is announced although no client asks for it, `messages` goes to the client's stderr,
    and a `broken` server stops in the middle of the pack.
    """
    sha = repository.git("rev-parse", "HEAD")
    pack = repository.git_bytes(
        "pack-objects", "--stdout", "--revs", "-q", stdin=f"{sha}\n".encode()
    )
    if broken:
        pack = pack[: len(pack) // 2]

    class Handler(_QuietHandler):
        def do_GET(self) -> None:
            lines = [b"version 2\n", b"ls-refs\n", b"fetch=shallow\n", b"object-format=sha1\n"]
            self.reply(
                _line(b"# service=git-upload-pack\n")
                + _FLUSH
                + b"".join(_line(line) for line in lines)
                + _FLUSH,
                "application/x-git-upload-pack-advertisement",
            )

        def do_POST(self) -> None:
            request = self.rfile.read(int(self.headers["Content-Length"]))
            if b"command=ls-refs" in request:
                body = _line(f"{sha} HEAD\n".encode()) + _FLUSH
            else:
                body = _line(b"shallow-info\n") + _line(f"shallow {sha}".encode()) + _DELIMITER
                if pack_uri is not None:
                    entry = f"{'1' * 40} {pack_uri}\n".encode()
                    body += _line(b"packfile-uris\n") + _line(entry) + _DELIMITER
                body += _line(b"packfile\n") + _sideband(2, messages) + _sideband(1, pack) + _FLUSH
            self.reply(body, "application/x-git-upload-pack-result")

    with _serve(Handler) as url:
        yield f"{url}/repo"


def plain_http(url: str) -> Remote:
    """Like `resolve_remote`, for a server without TLS on the loopback interface."""
    return Remote(url, "http", {})
