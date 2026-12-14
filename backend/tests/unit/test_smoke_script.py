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


@contextmanager
def _stack(answers: dict[str, Any]) -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            """Keep the test output readable."""

        def do_GET(self) -> None:
            path = self.path.partition("?")[0]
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
    with _stack(answers) as url:
        result = subprocess.run(
            ["bash"],  # noqa: S607
            input=source,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            env={**os.environ, "API_URL": url, "WEB_URL": url, "SMOKE_WAIT_SECONDS": "5"},
        )

    assert result.returncode == 1
    assert message in result.stderr
    assert MARKER not in result.stdout + result.stderr
