"""What the smoke test prints when it fails may end up in a public log."""

import json
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).parents[3] / "scripts" / "smoke.sh"
MARKER = "privatetextofadocument"
TOKEN = "a-token-that-only-the-tests-know"  # noqa: S105
SESSION = "s" * 43

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or shutil.which("curl") is None, reason="needs bash and curl"
)

HEALTH = {"status": "ok", "database": "ok", "embedder": "ok"}
COUNTS = {"function": 146, "class": 209, "method": 795, "section": 275}
SOURCE = {"id": "s1", "name": "resilience", "status": "ready", "chunk_count": 1425}
STATUS = {"id": "s1", "status": "ready", "error": None, "total": 1425, "chunks_by_kind": COUNTS}
EXPERIMENT = {"id": "e1", "name": "Keyword, vector and hybrid"}
# Tells the run of the current golden set from older ones.
EVAL_SET = {"eval_set": {"id": "g1", "name": "resilience"}}


type Refusal = tuple[int, str, dict[str, str]]
WRONG_TOKEN: Refusal = (401, "invalid_token", {})


@contextmanager
def _stack(answers: dict[str, Any], refusal: Refusal = WRONG_TOKEN) -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            """Keep the test output readable."""

        signed_in = False

        def is_admitted(self, path: str) -> bool:
            if not path.startswith("/api/") or path == "/api/health":
                return True
            if self.headers["Authorization"] == f"Bearer {TOKEN}":
                return True
            return Handler.signed_in and self.headers["Cookie"] == f"rankwise_session={SESSION}"

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            Handler.signed_in = body == {"token": TOKEN}
            if not Handler.signed_in:
                status, code, headers = refusal
                data = json.dumps({"error": {"code": code, "message": ""}}).replace(" ", "")
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data.encode())
                return
            self.send_response(204)
            if Handler.signed_in:
                cookie = f"rankwise_session={SESSION}; HttpOnly; Path=/api; SameSite=strict"
                self.send_header("Set-Cookie", cookie)
            self.end_headers()

        def do_DELETE(self) -> None:
            Handler.signed_in = False
            self.send_response(204)
            self.end_headers()

        def do_GET(self) -> None:
            path = self.path.partition("?")[0]
            if not self.is_admitted(path):
                data = b'{"error":{"code":"unauthenticated","message":""}}'
                self.send_response(401)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            body = answers.get(path, {"error": {"code": "not_found", "message": "Not Found"}})
            data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
            data = data.replace(b'": ', b'":').replace(b', "', b',"')
            self.send_response(200 if path in answers else 404)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


GOOD: dict[str, Any] = {
    "/": '<div id="root"><script src="/assets/a.js">',
    "/assets/a.js": "x",
    "/api/health": HEALTH,
    "/api/sources": {"items": [SOURCE]},
    "/api/sources/s1": SOURCE,
    "/api/sources/s1/status": STATUS,
    "/api/eval-sets": {"items": [{"id": "g1", "name": "resilience"}]},
}


@pytest.mark.parametrize(
    ("broken", "message"),
    [
        pytest.param(
            {"/api/sources": {"items": [{"id": "x", "name": MARKER, "uri": MARKER}]}},
            "demo corpus is not among",
            id="another source",
        ),
        pytest.param(
            {"/api/sources/s1/status": STATUS | {"status": "failed", "error": MARKER}},
            "could not be ingested",
            id="failed source",
        ),
        pytest.param(
            {"/api/sources/s1/status": STATUS | {"error": MARKER, "chunks_by_kind": {}}},
            "expected at least",
            id="too few chunks",
        ),
        pytest.param(
            {"/api/search": {"query": MARKER, "results": []}}, "no result", id="empty search"
        ),
        pytest.param(
            {"/api/search": {"results": [{"chunk_key": "a.md#x#1", "text": MARKER}]}},
            "does not explain",
            id="unexplained search",
        ),
        pytest.param(
            {"/api/experiments": {"items": [{"id": "x", "name": MARKER}]}},
            "no default experiment",
            id="another experiment",
        ),
        pytest.param(
            {"/api/experiments/e1": {"id": "e1", "status": "failed", "error": MARKER} | EVAL_SET},
            "experiment failed",
            id="failed experiment",
        ),
        pytest.param(
            {
                "/api/experiments/e1": {
                    "status": "done",
                    "variants": [{"label": MARKER, "metrics": {}}],
                    "per_query": [{"query": MARKER}],
                }
                | EVAL_SET
            },
            "missing or out of range",
            id="missing metrics",
        ),
    ],
)
def test_a_failure_prints_no_content(broken: dict[str, Any], message: str) -> None:
    answers = GOOD | {"/api/experiments": {"items": [EXPERIMENT]}} | broken
    # The other cases are about what comes before or after the searches.
    source = SCRIPT.read_text(encoding="utf-8")
    if "/api/search" not in broken:
        source = source.replace('do check_search "$mode"; done', "do true; done")
    result = _run(source, answers)

    assert result.returncode == 1
    assert message in result.stderr
    for secret in (MARKER, TOKEN, SESSION):
        assert secret not in result.stdout + result.stderr
    assert "signing in and out works" in result.stdout


def _run(
    source: str, answers: dict[str, Any], refusal: Refusal = WRONG_TOKEN
) -> subprocess.CompletedProcess[str]:
    with _stack(answers, refusal) as url:
        return subprocess.run(
            ["bash"],  # noqa: S607
            input=source,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            env={
                **os.environ,
                "API_URL": url,
                "WEB_URL": url,
                "SMOKE_WAIT_SECONDS": "5",
                "RANKWISE_ACCESS_TOKEN": TOKEN,
            },
        )


@pytest.mark.parametrize(
    ("refusal", "accepted"),
    [
        (WRONG_TOKEN, True),
        # Somebody else has used up the attempts.
        ((429, "too_many_attempts", {"Retry-After": "42"}), True),
        ((429, "too_many_attempts", {}), False),
        ((429, "too_many_requests", {"Retry-After": "42"}), False),
        ((401, "unauthenticated", {}), False),
        ((500, "internal_error", {}), False),
    ],
)
def test_a_wrong_token_may_meet_the_limit(refusal: Refusal, accepted: bool) -> None:
    result = _run(SCRIPT.read_text(encoding="utf-8"), GOOD, refusal)

    assert ("signing in and out works" in result.stdout) is accepted
    assert ("a wrong token is not refused" in result.stderr) is not accepted
