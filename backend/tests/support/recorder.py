"""Collects the spans and metrics of a test in memory."""

from collections.abc import Mapping
from functools import cache
from typing import Any

from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import (
    HistogramDataPoint,
    InMemoryMetricReader,
    NumberDataPoint,
)
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter


@cache
def _install() -> tuple[InMemorySpanExporter, InMemoryMetricReader]:
    """The providers are global and can be set only once per process."""
    exporter, reader = InMemorySpanExporter(), InMemoryMetricReader()
    tracers = TracerProvider(shutdown_on_exit=False)
    tracers.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(tracers)
    metrics.set_meter_provider(MeterProvider([reader], shutdown_on_exit=False))
    return exporter, reader


class Recorder:
    def __init__(self) -> None:
        self._exporter, self._reader = _install()
        self._exporter.clear()
        self._before = self._totals()

    def spans(self) -> list[ReadableSpan]:
        return list(self._exporter.get_finished_spans())

    def span(self, name: str) -> ReadableSpan:
        (span,) = (span for span in self.spans() if span.name == name)
        return span

    def counts(self, metric: str) -> dict[frozenset[tuple[str, Any]], float]:
        """How much a counter, or the count of a histogram, grew during this test, by labels."""
        grown = {
            labels: value - self._before.get((name, labels), 0)
            for (name, labels), value in self._totals().items()
            if name == metric
        }
        return {labels: value for labels, value in grown.items() if value}

    def _totals(self) -> dict[tuple[str, frozenset[tuple[str, Any]]], float]:
        data = self._reader.get_metrics_data()
        totals: dict[tuple[str, frozenset[tuple[str, Any]]], float] = {}
        for resource in data.resource_metrics if data else []:
            for scope in resource.scope_metrics:
                for metric in scope.metrics:
                    for point in metric.data.data_points:
                        if isinstance(point, HistogramDataPoint):
                            value: float = point.count
                        else:
                            assert isinstance(point, NumberDataPoint)
                            value = point.value
                        totals[metric.name, labels(point.attributes or {})] = value
        return totals


def labels(attributes: Mapping[str, Any]) -> frozenset[tuple[str, Any]]:
    return frozenset(attributes.items())
