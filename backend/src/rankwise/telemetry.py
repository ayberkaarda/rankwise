"""Traces, metrics and JSON logs of the API and the worker.

Nothing in here may carry what users type or upload: no query text, document text, file name, URL
or credential. Attributes take their values from small fixed sets, apart from the id of a source on
a span. An exception contributes its type, and its message only if that cannot quote any data.

Without `OTEL_EXPORTER_OTLP_ENDPOINT` the tracer and the instruments below do nothing.
"""

import json
import logging
import os
import socket
import threading
import traceback
from collections.abc import AsyncIterator, Callable, Iterator, Mapping, MutableMapping
from contextlib import AbstractContextManager, asynccontextmanager, contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from http import HTTPStatus
from time import perf_counter
from typing import Any
from urllib.parse import urlsplit

import psycopg
from fastapi.telemetry import TelemetryConfig
from opentelemetry import metrics, trace
from opentelemetry.context import Context
from opentelemetry.trace import Span, SpanKind, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from rankwise import __version__

logger = logging.getLogger(__name__)

ENDPOINT_VARIABLE = "OTEL_EXPORTER_OTLP_ENDPOINT"
# How long a process that ends may wait for its last spans and metrics to leave.
_FLUSH_SECONDS = 1.0
_PROBE_SECONDS = 0.25

# Seconds. The database and the model answer within milliseconds, a search is cut off after 10 s.
_SEARCH_BUCKETS = (
    *(0.001, 0.0025, 0.005, 0.0075, 0.01, 0.015, 0.02, 0.025, 0.03, 0.04, 0.05, 0.075),
    *(0.1, 0.15, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)
_STAGE_BUCKETS = (0.0001, 0.00025, 0.0005, *_SEARCH_BUCKETS)
_INGEST_BUCKETS = (
    0.01,
    0.05,
    0.1,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
    30.0,
    60.0,
    120.0,
    300.0,
    900.0,
    3600.0,
)

# Both are proxies until `telemetry` installs the real providers.
_tracer = trace.get_tracer("rankwise", __version__)
_meter = metrics.get_meter("rankwise", __version__)

_http_duration = _meter.create_histogram(
    "http.server.request.duration",
    unit="s",
    description="Time to answer an HTTP request",
    explicit_bucket_boundaries_advisory=_SEARCH_BUCKETS,
)
_search_duration = _meter.create_histogram(
    "rankwise.search.duration",
    unit="s",
    description="Time of one search",
    explicit_bucket_boundaries_advisory=_SEARCH_BUCKETS,
)
_search_stage_duration = _meter.create_histogram(
    "rankwise.search.stage.duration",
    unit="s",
    description="Time of one completed stage of a search",
    explicit_bucket_boundaries_advisory=_STAGE_BUCKETS,
)
_ingest_jobs = _meter.create_counter(
    "rankwise.ingest.jobs", unit="{job}", description="Ingestion runs that ended"
)
_ingest_stage_duration = _meter.create_histogram(
    "rankwise.ingest.stage.duration",
    unit="s",
    description="Time of one completed stage of an ingestion",
    explicit_bucket_boundaries_advisory=_INGEST_BUCKETS,
)
_ingest_chunks = _meter.create_counter(
    "rankwise.ingest.chunks", unit="{chunk}", description="Chunks written to the index"
)
_experiment_duration = _meter.create_histogram(
    "rankwise.experiment.duration",
    unit="s",
    description="Time of one run of an experiment",
    explicit_bucket_boundaries_advisory=_INGEST_BUCKETS,
)
_expired_leases = _meter.create_counter(
    "rankwise.job.expired_leases", unit="{lease}", description="Jobs whose worker disappeared"
)
_queue_jobs = _meter.create_gauge(
    "rankwise.ingest.queue.jobs", unit="{job}", description="Sources waiting or being ingested"
)


# --- Spans and metrics ------------------------------------------------------------------------


@contextmanager
def _span(
    name: str,
    attributes: Mapping[str, str],
    kind: SpanKind = SpanKind.INTERNAL,
    parent: Context | None = None,
    expected: tuple[type[Exception], ...] = (),
) -> Iterator[Span]:
    """A span that records the type of an exception, but never its message.

    An exception that is `expected` ends the span like any other way out.
    """
    with _tracer.start_as_current_span(
        name,
        parent,
        kind,
        attributes,
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            yield span
        except expected:
            raise
        except BaseException as error:
            span.set_attribute("error.type", type(error).__name__)
            span.set_status(StatusCode.ERROR)
            raise


_unobserved: ContextVar[bool] = ContextVar("searches_unobserved", default=False)


@contextmanager
def searches_unobserved() -> Iterator[None]:
    """Run searches without spans and measurements."""
    token = _unobserved.set(True)
    try:
        yield
    finally:
        _unobserved.reset(token)


@contextmanager
def observe_search(
    mode: str, fusion: str | None, outcomes: Mapping[type[BaseException], str]
) -> Iterator[None]:
    """Cover one search. `outcomes` names the exceptions that are more than an `error`."""
    if _unobserved.get():
        yield
        return
    # The SDK keeps an enum member and its value apart, so labels are always plain text.
    attributes = {"search.mode": str(mode), "search.fusion": str(fusion or "none")}
    outcome = "ok"
    start = perf_counter()
    with _span("search", attributes) as span:
        try:
            yield
        except BaseException as error:
            # What is no Exception is a cancellation.
            fallback = "error" if isinstance(error, Exception) else "cancelled"
            outcome = outcomes.get(type(error), fallback)
            raise
        finally:
            span.set_attribute("outcome", outcome)
            # Inside the span, so that the histogram keeps its trace as an example.
            _search_duration.record(perf_counter() - start, attributes | {"outcome": outcome})


@contextmanager
def observe_search_stage(stage: str, mode: str, fusion: str | None) -> Iterator[None]:
    if _unobserved.get():
        yield
        return
    attributes = {"search.stage": stage, "search.mode": str(mode)}
    with _span(stage, attributes | {"search.fusion": str(fusion or "none")}):
        start = perf_counter()
        yield
        _search_stage_duration.record(perf_counter() - start, attributes)


@dataclass(slots=True)
class JobRun:
    """How a job ended. Whoever runs it fills it in."""

    outcome: str = "error"


@contextmanager
def observe_ingestion(source_id: object, source_kind: str) -> Iterator[JobRun]:
    """Cover one run of a source."""
    run = JobRun()
    attributes = {"source.kind": str(source_kind)}
    with _span("ingest", attributes | {"source.id": str(source_id)}, SpanKind.CONSUMER) as span:
        try:
            yield run
        finally:
            span.set_attribute("outcome", run.outcome)
            if run.outcome in ("failed", "timeout"):
                span.set_status(StatusCode.ERROR)
            _ingest_jobs.add(1, attributes | {"outcome": run.outcome})


@contextmanager
def observe_ingest_stage(stage: str) -> Iterator[None]:
    attributes = {"ingest.stage": stage}
    with _span(stage, attributes):
        start = perf_counter()
        yield
        _ingest_stage_duration.record(perf_counter() - start, attributes)


@contextmanager
def observe_experiment(experiment_id: object) -> Iterator[JobRun]:
    """Cover one run of an experiment."""
    run = JobRun()
    start = perf_counter()
    with _span("experiment", {"experiment.id": str(experiment_id)}, SpanKind.CONSUMER) as span:
        try:
            yield run
        finally:
            span.set_attribute("outcome", run.outcome)
            if run.outcome in ("failed", "timeout"):
                span.set_status(StatusCode.ERROR)
            _experiment_duration.record(perf_counter() - start, {"outcome": run.outcome})


def observe_experiment_pass(
    kind: str, interruption: type[Exception]
) -> AbstractContextManager[Span]:
    """Cover all searches of one pass, which have no spans of their own."""
    return _span(f"{kind} pass", {"experiment.pass": kind}, expected=(interruption,))


def count_expired_leases(job_type: str, *, retried: bool, given_up: int) -> None:
    """Count the jobs whose worker disappeared, by what happened to them."""
    for action, count in (("retried", int(retried)), ("given_up", given_up)):
        if count:
            _expired_leases.add(count, {"job.type": job_type, "job.action": action})


def count_chunks(by_kind: Mapping[str, int]) -> None:
    for kind, count in by_kind.items():
        _ingest_chunks.add(count, {"chunk.kind": kind})


def record_queue(by_status: Mapping[str, int]) -> None:
    for status, count in by_status.items():
        _queue_jobs.set(count, {"status": status})


# --- HTTP -------------------------------------------------------------------------------------

_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
_SPAN_KEY = "rankwise.span"
# Probed every few seconds. It is counted, but not worth a trace and a log line.
_QUIET_ROUTES = frozenset({"/api/health"})
_propagator = TraceContextTextMapPropagator()


# FastAPI traces on its own as soon as there is a provider, and puts the query string into the span.
# It offers no way to leave that out.
FASTAPI_TELEMETRY: TelemetryConfig = {
    "tracing": False,
    "metrics": False,
    "logs": False,
    "operation_spans": False,
    "auto_configure": False,
}


class TelemetryMiddleware:
    """One span, one measurement and one log line per request, named after the route template."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        status = HTTPStatus.INTERNAL_SERVER_ERROR.value

        async def send_and_note(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        method = scope["method"] if scope["method"] in _METHODS else "_OTHER"
        quiet = scope["path"] in _QUIET_ROUTES
        start = perf_counter()
        with nullcontext(trace.INVALID_SPAN) if quiet else self._server_span(scope, method) as span:
            try:
                await self._app(scope, receive, send_and_note)
            finally:
                seconds = perf_counter() - start
                route = _route_template(scope)
                span.update_name(f"{method} {route}")
                span.set_attribute("http.route", route)
                span.set_attribute("http.response.status_code", status)
                if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
                    span.set_status(StatusCode.ERROR)
                labels = {
                    "http.request.method": method,
                    "http.route": route,
                    "http.response.status_code": status,
                }
                _http_duration.record(seconds, labels)
                if not quiet:
                    fields = {"method": method, "route": route, "status": status}
                    logger.info(
                        "request",
                        extra={"fields": fields | {"duration_ms": round(seconds * 1000, 2)}},
                    )

    @staticmethod
    @contextmanager
    def _server_span(scope: Scope, method: str) -> Iterator[Span]:
        # `tracestate` and `baggage` could bring in any text, so they are left behind.
        traceparent = Headers(scope=scope).get("traceparent", "")
        parent = _propagator.extract({"traceparent": traceparent}, Context())
        attributes = {"http.request.method": method}
        with _span(method, attributes, SpanKind.SERVER, parent) as span:
            # For the handler of unexpected errors, which runs outside of this middleware.
            scope[_SPAN_KEY] = span
            yield span


def _route_template(scope: Scope) -> str:
    """The path as it was declared. One that matches nothing may be any text, so it is not used."""
    # The route of an included router does not know its prefix. This context does.
    included = scope.get("fastapi", {}).get("effective_route_context")
    path: str = getattr(included or scope.get("route"), "path", "unmatched")
    return path


def request_span(scope: MutableMapping[str, Any]) -> AbstractContextManager[Any]:
    """Make the span of a request current again, so that a log line can name its trace."""
    span = scope.get(_SPAN_KEY)
    return nullcontext() if span is None else trace.use_span(span)


# --- Logs -------------------------------------------------------------------------------------

# Others may quote values: a database error repeats the parameters of its statement, for example.
_SAFE_MESSAGES = (OSError, psycopg.OperationalError)
_EXPORT_LOG_SECONDS = 600


class JsonFormatter(logging.Formatter):
    """One JSON object per line, with the trace that the line belongs to."""

    def __init__(self, service: str) -> None:
        super().__init__()
        self._service = service

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": self._service,
            "logger": record.name,
            "message": record.getMessage(),
        }
        context = trace.get_current_span().get_span_context()
        if context.is_valid:
            entry["trace_id"] = trace.format_trace_id(context.trace_id)
            entry["span_id"] = trace.format_span_id(context.span_id)
        entry |= getattr(record, "fields", {})
        if record.exc_info and record.exc_info[1] is not None:
            entry["exception"] = _describe(record.exc_info[1])
        return json.dumps(entry, ensure_ascii=False, default=str)


def _describe(error: BaseException, depth: int = 0) -> dict[str, Any]:
    """The types and the stack of an exception and its causes."""
    frames = traceback.extract_tb(error.__traceback__, limit=-20)
    entry: dict[str, Any] = {
        "type": type(error).__name__,
        "stack": [f"{frame.filename}:{frame.lineno} {frame.name}" for frame in frames],
    }
    if isinstance(error, _SAFE_MESSAGES):
        entry["message"] = str(error)
    if isinstance(error, psycopg.Error) and error.sqlstate:
        entry["sqlstate"] = error.sqlstate
    if depth < 5:
        if isinstance(error, BaseExceptionGroup):
            entry["exceptions"] = [_describe(inner, depth + 1) for inner in error.exceptions[:5]]
        cause = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
        if cause is not None:
            entry["cause"] = _describe(cause, depth + 1)
    return entry


def _limit_export_errors() -> Callable[[logging.LogRecord], bool]:
    """Let one complaint of the SDK through every ten minutes, not one per failed export."""
    silent_until = 0.0

    def allow(record: logging.LogRecord) -> bool:
        nonlocal silent_until
        if not record.name.startswith("opentelemetry"):
            return True
        if record.created < silent_until:
            return False
        silent_until = record.created + _EXPORT_LOG_SECONDS
        return True

    return allow


def configure_logging(service: str, level: str) -> None:
    """Write JSON lines to stderr, also for the server that runs the API."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter(service))
    handler.addFilter(_limit_export_errors())
    logging.basicConfig(level=level, handlers=[handler])
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        server = logging.getLogger(name)
        server.handlers.clear()
        # Its access log quotes the whole URL with the query. The middleware writes its own.
        server.propagate = name != "uvicorn.access"


# --- Export -----------------------------------------------------------------------------------


def is_exporting() -> bool:
    return bool(os.environ.get(ENDPOINT_VARIABLE, "").strip())


@asynccontextmanager
async def telemetry(service: str) -> AsyncIterator[None]:
    """Export spans and metrics while the process runs, if there is an endpoint to send them to."""
    stop = _start_export(service) if is_exporting() else None
    try:
        yield
    finally:
        if stop is not None:
            _finish_within(stop, _FLUSH_SECONDS)


def _start_export(service: str) -> Callable[[], None] | None:
    """Install the providers. Wrong settings are reported, and cost the telemetry only."""
    try:
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import (
            MetricExportResult,
            MetricsData,
            PeriodicExportingMetricReader,
        )
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        # Metrics leave every few seconds, so their last export tells if the collector is there.
        unreachable = False

        class MetricExporter(OTLPMetricExporter):
            def export(
                self,
                metrics_data: MetricsData,
                timeout_millis: float | None = 10_000,
                **options: Any,
            ) -> MetricExportResult:
                nonlocal unreachable
                result = super().export(metrics_data, timeout_millis, **options)
                unreachable = result is not MetricExportResult.SUCCESS
                return result

        endpoint = urlsplit(os.environ[ENDPOINT_VARIABLE].strip())
        default_port = 443 if endpoint.scheme == "https" else 80
        address = (endpoint.hostname or "", endpoint.port or default_port)
        resource = Resource.create(
            {
                "service.name": service,
                "service.version": __version__,
                "service.instance.id": socket.gethostname(),
            }
        )
        # Their own exit handlers would wait for a collector that is gone.
        tracers = TracerProvider(resource=resource, shutdown_on_exit=False)
        tracers.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        reader = PeriodicExportingMetricReader(MetricExporter())
        meters = MeterProvider([reader], resource, shutdown_on_exit=False)
    except Exception:
        logger.exception("telemetry is not configured correctly and stays off")
        return None
    trace.set_tracer_provider(tracers)
    metrics.set_meter_provider(meters)

    def stop() -> None:
        # An exporter that cannot connect would use up the whole time with its retries, and so can
        # looking up the name of a container that is gone.
        if unreachable:
            return
        socket.create_connection(address, timeout=_PROBE_SECONDS).close()
        both = [
            threading.Thread(target=end, daemon=True) for end in (tracers.shutdown, meters.shutdown)
        ]
        for thread in both:
            thread.start()
        for thread in both:
            thread.join()

    return stop


def _finish_within(action: Callable[[], None], seconds: float) -> None:
    """Run `action` for at most this long. A thread that is left behind ends with the process."""

    def run() -> None:
        try:
            action()
        except Exception:
            logger.warning("the last spans and metrics could not be sent", exc_info=True)

    thread = threading.Thread(target=run, name="telemetry-flush", daemon=True)
    thread.start()
    thread.join(seconds)
