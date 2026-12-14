import asyncio
import json
import logging
import os
import socket
import subprocess
import sys
import textwrap
from collections.abc import Iterator

import psycopg
import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from opentelemetry.trace import SpanKind, StatusCode, format_trace_id
from sqlalchemy.exc import OperationalError, StatementError

from rankwise import telemetry
from rankwise.api.errors import install_error_handlers
from rankwise.telemetry import JsonFormatter
from tests.support.recorder import Recorder, labels

SECRET = "my-private-words"  # noqa: S105 - what a user could have typed
TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"


@pytest.fixture
def recorder() -> Recorder:
    return Recorder()


@pytest.fixture
def lines(caplog: pytest.LogCaptureFixture) -> Iterator[list[dict[str, object]]]:
    """The JSON lines of the test, formatted when they are written, as the trace is known then."""
    entries: list[dict[str, object]] = []
    formatter = JsonFormatter("test")

    class Collector(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            entries.append(json.loads(formatter.format(record)))

    handler = Collector()
    caplog.set_level(logging.INFO)
    logging.getLogger().addHandler(handler)
    yield entries
    logging.getLogger().removeHandler(handler)


@pytest.fixture
def client() -> AsyncClient:
    app = FastAPI(telemetry=telemetry.FASTAPI_TELEMETRY)
    install_error_handlers(app)
    app.add_middleware(telemetry.TelemetryMiddleware)

    @app.get("/api/health")
    async def health() -> str:
        return "ok"

    @app.get("/api/items/{item_id}")
    async def get_item(item_id: str, q: str = "") -> str:
        if item_id == "missing":
            raise HTTPException(404)
        if item_id == "broken":
            raise RuntimeError(f"cannot handle {q}")
        return item_id

    transport = ASGITransport(app, raise_app_exceptions=False)
    return AsyncClient(transport=transport, base_url="http://test")


async def test_a_request_is_named_after_its_route_only(
    client: AsyncClient, recorder: Recorder, lines: list[dict[str, object]]
) -> None:
    headers = {
        "traceparent": f"00-{TRACE_ID}-00f067aa0ba902b7-01",
        "tracestate": f"vendor={SECRET}",
        "user-agent": SECRET,
    }
    await client.get(f"/api/items/{SECRET}", params={"q": SECRET}, headers=headers)

    (span,) = recorder.spans()
    assert span.name == "GET /api/items/{item_id}"
    assert span.kind is SpanKind.SERVER
    assert span.context is not None
    assert format_trace_id(span.context.trace_id) == TRACE_ID
    assert SECRET not in span.to_json()
    assert recorder.counts("http.server.request.duration") == {
        labels(
            {
                "http.request.method": "GET",
                "http.route": "/api/items/{item_id}",
                "http.response.status_code": 200,
            }
        ): 1
    }
    (line,) = (line for line in lines if line["logger"] == "rankwise.telemetry")
    assert line["trace_id"] == TRACE_ID
    assert (line["route"], line["status"]) == ("/api/items/{item_id}", 200)
    assert SECRET not in json.dumps(line)


async def test_unknown_paths_and_methods_share_one_label(
    client: AsyncClient, recorder: Recorder
) -> None:
    await client.get("/a")
    await client.get("/b")
    await client.request("BREW", "/c")

    assert sorted(span.name for span in recorder.spans()) == [
        "GET unmatched",
        "GET unmatched",
        "_OTHER unmatched",
    ]
    assert len(recorder.counts("http.server.request.duration")) == 2


async def test_health_checks_are_counted_but_not_traced(
    client: AsyncClient, recorder: Recorder, lines: list[dict[str, object]]
) -> None:
    await client.get("/api/health")

    assert recorder.spans() == []
    assert [line for line in lines if line["logger"] != "httpx"] == []
    assert sum(recorder.counts("http.server.request.duration").values()) == 1


async def test_client_errors_do_not_mark_the_span(client: AsyncClient, recorder: Recorder) -> None:
    await client.get("/api/items/missing")

    (span,) = recorder.spans()
    assert span.status.status_code is StatusCode.UNSET


async def test_an_unexpected_error_is_logged_with_its_trace_and_without_its_message(
    client: AsyncClient, recorder: Recorder, lines: list[dict[str, object]]
) -> None:
    response = await client.get("/api/items/broken", params={"q": SECRET})

    assert response.status_code == 500
    (span,) = recorder.spans()
    assert span.status.status_code is StatusCode.ERROR
    assert span.attributes is not None
    assert span.attributes["error.type"] == "RuntimeError"
    assert span.attributes["http.response.status_code"] == 500
    assert span.events == ()
    (error,) = (line for line in lines if line["level"] == "ERROR")
    assert span.context is not None
    assert error["trace_id"] == format_trace_id(span.context.trace_id)
    assert isinstance(error["exception"], dict)
    assert error["exception"]["type"] == "RuntimeError"
    assert any("get_item" in frame for frame in error["exception"]["stack"])
    own = [line for line in lines if line["logger"] != "httpx"]
    assert SECRET not in json.dumps([span.to_json(), *own])


def _log(error: BaseException) -> dict[str, dict[str, object]]:
    record = logging.LogRecord("x", logging.ERROR, "", 0, "m", None, (type(error), error, None))
    entry: dict[str, dict[str, object]] = json.loads(JsonFormatter("test").format(record))
    assert "trace_id" not in entry
    return entry


def test_database_errors_are_logged_without_their_parameters() -> None:
    timeout = psycopg.errors.QueryCanceled("canceling statement due to statement timeout")
    wrapped = OperationalError("SELECT %(q)s", {"q": SECRET}, timeout)
    wrapped.__cause__ = timeout
    group = ExceptionGroup("several", [wrapped, StatementError("no", "SELECT", SECRET, None)])

    entry = _log(group)

    assert SECRET not in json.dumps(entry)
    assert "canceling statement" in json.dumps(entry)
    assert "57014" in json.dumps(entry)


def test_a_cause_that_refers_to_itself_is_cut_off() -> None:
    first, second = RuntimeError(), RuntimeError()
    first.__cause__, second.__cause__ = second, first

    assert _log(first)["exception"]["type"] == "RuntimeError"


def test_the_exporter_may_complain_once_in_a_while() -> None:
    allow = telemetry._limit_export_errors()

    def seen(name: str, after: float) -> bool:
        record = logging.LogRecord(name, logging.ERROR, "", 0, "m", None, None)
        record.created = after
        return allow(record)

    name = "opentelemetry.exporter"
    assert [seen(name, 1), seen(name, 5), seen("rankwise", 5), seen(name, 700)] == [
        True,
        False,
        True,
        True,
    ]


class _SlowError(Exception):
    pass


@pytest.mark.parametrize(
    ("error", "outcome"),
    [
        (None, "ok"),
        (_SlowError(SECRET), "timeout"),
        (RuntimeError(SECRET), "error"),
        (asyncio.CancelledError(SECRET), "cancelled"),
    ],
)
def test_a_search_is_measured_by_mode_and_outcome(
    error: BaseException | None, outcome: str, recorder: Recorder
) -> None:
    try:
        with telemetry.observe_search("hybrid", "rrf", {_SlowError: "timeout"}):
            if error:
                raise error
    except BaseException as raised:
        assert raised is error  # noqa: PT017 - also for a cancellation

    expected = {"search.mode": "hybrid", "search.fusion": "rrf", "outcome": outcome}
    assert recorder.counts("rankwise.search.duration") == {labels(expected): 1}
    span = recorder.span("search")
    assert SECRET not in span.to_json()
    assert (span.status.status_code is StatusCode.ERROR) is (error is not None)


def test_a_stage_that_failed_is_not_timed(recorder: Recorder) -> None:
    with (
        pytest.raises(RuntimeError),
        telemetry.observe_search_stage("embed", "vector", None),
    ):
        raise RuntimeError

    assert recorder.counts("rankwise.search.stage.duration") == {}
    assert recorder.span("embed").status.status_code is StatusCode.ERROR


_PROCESS = """
    import asyncio, os, time
    from rankwise import telemetry

    async def main():
        async with telemetry.telemetry("test"):
            with telemetry.observe_search("keyword", None, {}):
                pass
            print("worked")
            await asyncio.sleep(float(os.environ.get("WORK_SECONDS", "0")))
            global ended
            ended = time.monotonic()

    telemetry.configure_logging("test", "INFO")
    asyncio.run(main())
    print(time.monotonic() - ended)
"""


def _run(endpoint: str, **environment: str) -> tuple[float, str]:
    """Return how long the end of the process took, and its log."""
    result = subprocess.run(  # noqa: S603 - fixed program
        [sys.executable, "-c", textwrap.dedent(_PROCESS)],
        env={**os.environ, telemetry.ENDPOINT_VARIABLE: endpoint, **environment},
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    worked, seconds = result.stdout.split()
    assert worked == "worked"
    return float(seconds), result.stderr


def test_a_process_ends_at_once_when_the_collector_is_down() -> None:
    seconds, _ = _run("http://127.0.0.1:1")

    assert seconds < 0.8


def test_a_process_does_not_wait_for_a_collector_that_hangs() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        seconds, _ = _run(f"http://127.0.0.1:{server.getsockname()[1]}")

    assert telemetry._FLUSH_SECONDS * 0.9 < seconds < 2.5


def test_a_process_does_not_wait_again_after_an_export_has_failed() -> None:
    quick = {"OTEL_METRIC_EXPORT_INTERVAL": "100", "OTEL_EXPORTER_OTLP_TIMEOUT": "0.1"}
    with socket.create_server(("127.0.0.1", 0)) as server:
        endpoint = f"http://127.0.0.1:{server.getsockname()[1]}"
        seconds, _ = _run(endpoint, WORK_SECONDS="1.5", **quick)

    assert seconds < telemetry._FLUSH_SECONDS / 2


@pytest.mark.parametrize("setting", ["OTEL_METRIC_EXPORT_INTERVAL", "OTEL_BSP_MAX_QUEUE_SIZE"])
def test_wrong_settings_switch_only_the_telemetry_off(setting: str) -> None:
    _, log = _run("http://127.0.0.1:1", **{setting: "-1"})

    assert "telemetry is not configured correctly" in log


def test_nothing_is_started_without_an_endpoint() -> None:
    seconds, log = _run("")

    assert seconds < 0.2
    assert log == ""


def test_recording_without_an_endpoint_costs_next_to_nothing() -> None:
    """Five stages and a search per request. The bound is far above what any machine needs."""
    script = """
        import time
        from rankwise import telemetry
        start = time.perf_counter()
        for _ in range(1000):
            with telemetry.observe_search_stage("embed", "vector", None):
                pass
        print(time.perf_counter() - start)
    """
    result = subprocess.run(  # noqa: S603 - fixed program
        [sys.executable, "-c", textwrap.dedent(script)], capture_output=True, text=True, check=True
    )
    print(result.stdout)
    assert float(result.stdout) < 0.5
