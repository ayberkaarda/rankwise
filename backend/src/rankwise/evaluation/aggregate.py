"""Aggregate retrieval measurements and compare variants on paired queries."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import isfinite
from typing import Literal, TypedDict

import numpy as np

from rankwise.evaluation.metrics import mean, percentile

_BOOTSTRAP_SEED = 0
_BOOTSTRAP_RESAMPLES = 10_000
_BOOTSTRAP_BATCH_SIZE = 256

SearchMode = Literal["keyword", "vector", "hybrid"]
RetrievalMetrics = TypedDict(
    "RetrievalMetrics", {"recall@5": float, "recall@10": float, "mrr@10": float, "ndcg@10": float}
)
CategoryMetrics = TypedDict("CategoryMetrics", {"ndcg@10": float})


@dataclass(frozen=True, slots=True)
class QueryMeasurement:
    """One quality measurement and the service latencies for a query after warm-up."""

    query_id: str
    category: str
    recall_at_5: float
    recall_at_10: float
    mrr_at_10: float
    ndcg_at_10: float
    latencies_ms: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class VariantMeasurements:
    label: str
    mode: SearchMode
    queries: Sequence[QueryMeasurement]


class LatencyPercentiles(TypedDict):
    p50: float
    p95: float


class Comparison(TypedDict):
    baseline: str
    metric: Literal["ndcg@10"]
    delta: float
    # Null for a single query, which says nothing about how much queries differ.
    ci_low: float | None
    ci_high: float | None


@dataclass(frozen=True, slots=True)
class VariantAggregate:
    label: str
    metrics: RetrievalMetrics
    latency_ms: LatencyPercentiles
    comparison: Comparison | None


@dataclass(frozen=True, slots=True)
class CategoryAggregate:
    category: str
    query_count: int
    by_variant: dict[str, CategoryMetrics]


@dataclass(frozen=True, slots=True)
class ExperimentAggregate:
    variants: tuple[VariantAggregate, ...]
    by_category: tuple[CategoryAggregate, ...]
    best_variant: str
    baseline: str | None


def paired_bootstrap_ndcg(
    candidate: Mapping[str, float], baseline: Mapping[str, float]
) -> tuple[float, float]:
    """Return the percentile 95% interval for candidate minus baseline mean nDCG@10."""
    if not candidate or candidate.keys() != baseline.keys():
        raise ValueError("paired bootstrap requires the same non-empty query IDs on both sides")
    differences = np.array(
        [candidate[query_id] - baseline[query_id] for query_id in sorted(candidate)],
        dtype=np.float64,
    )
    rng = np.random.default_rng(_BOOTSTRAP_SEED)
    means = np.empty(_BOOTSTRAP_RESAMPLES, dtype=np.float64)
    for start in range(0, _BOOTSTRAP_RESAMPLES, _BOOTSTRAP_BATCH_SIZE):
        stop = min(start + _BOOTSTRAP_BATCH_SIZE, _BOOTSTRAP_RESAMPLES)
        indices = rng.integers(differences.size, size=(stop - start, differences.size))
        means[start:stop] = differences[indices].mean(axis=1)
    low, high = np.percentile(means, [2.5, 97.5], method="linear")
    return float(low), float(high)


def aggregate(variants: Sequence[VariantMeasurements]) -> ExperimentAggregate:
    """Summarize equally weighted queries and pool the measured latencies within each variant.

    Break nDCG@10 ties by ascending label. Leave comparisons empty for the baseline itself
    and for experiments without a keyword or vector variant, and their intervals for a single query.
    """
    if not variants:
        raise ValueError("at least one variant is required")
    indexed = _index_variants(variants)
    query_ids = sorted(indexed[variants[0].label])
    scores = {
        label: {query_id: queries[query_id].ndcg_at_10 for query_id in query_ids}
        for label, queries in indexed.items()
    }
    means = {label: mean(values.values()) for label, values in scores.items()}
    ranking = sorted(means, key=lambda label: (-means[label], label))
    single_modes = {variant.label for variant in variants if variant.mode in {"keyword", "vector"}}
    baseline = next((label for label in ranking if label in single_modes), None)

    summaries: list[VariantAggregate] = []
    for label, measurements in indexed.items():
        queries = measurements.values()
        latencies = [sample for query in queries for sample in query.latencies_ms]
        comparison = None
        if baseline is not None and label != baseline:
            ci_low, ci_high = None, None
            if len(query_ids) > 1:
                ci_low, ci_high = paired_bootstrap_ndcg(scores[label], scores[baseline])
            comparison = Comparison(
                baseline=baseline,
                metric="ndcg@10",
                delta=means[label] - means[baseline],
                ci_low=ci_low,
                ci_high=ci_high,
            )
        summaries.append(
            VariantAggregate(
                label=label,
                metrics={
                    "recall@5": mean(query.recall_at_5 for query in queries),
                    "recall@10": mean(query.recall_at_10 for query in queries),
                    "mrr@10": mean(query.mrr_at_10 for query in queries),
                    "ndcg@10": means[label],
                },
                latency_ms={"p50": percentile(latencies, 50), "p95": percentile(latencies, 95)},
                comparison=comparison,
            )
        )

    categories: dict[str, list[str]] = defaultdict(list)
    for query_id in query_ids:
        categories[indexed[variants[0].label][query_id].category].append(query_id)
    by_category = tuple(
        CategoryAggregate(
            category=category,
            query_count=len(ids),
            by_variant={
                label: {"ndcg@10": mean(values[query_id] for query_id in ids)}
                for label, values in scores.items()
            },
        )
        for category, ids in sorted(categories.items())
    )
    return ExperimentAggregate(tuple(summaries), by_category, ranking[0], baseline)


def _index_variants(
    variants: Sequence[VariantMeasurements],
) -> dict[str, dict[str, QueryMeasurement]]:
    indexed: dict[str, dict[str, QueryMeasurement]] = {}
    reference: dict[str, QueryMeasurement] = {}
    for variant in variants:
        if variant.label in indexed:
            raise ValueError(f"duplicate variant label {variant.label!r}")
        queries: dict[str, QueryMeasurement] = {}
        for query in variant.queries:
            where = f"variant {variant.label!r}, query {query.query_id!r}"
            if query.query_id in queries:
                raise ValueError(f"{where}: duplicate query ID")
            metrics = (query.recall_at_5, query.recall_at_10, query.mrr_at_10, query.ndcg_at_10)
            if any(not 0 <= metric <= 1 for metric in metrics):
                raise ValueError(f"{where}: retrieval metrics must be between 0 and 1")
            if not query.latencies_ms or any(
                not isfinite(sample) or sample < 0 for sample in query.latencies_ms
            ):
                raise ValueError(f"{where}: at least one finite, non-negative latency is required")
            queries[query.query_id] = query

        if not indexed:
            if not queries:
                raise ValueError(f"variant {variant.label!r}: at least one query is required")
            reference = queries
        elif queries.keys() != reference.keys():
            missing = sorted(reference.keys() - queries.keys())
            extra = sorted(queries.keys() - reference.keys())
            raise ValueError(
                f"variant {variant.label!r} must cover the same queries "
                f"(missing: {missing}, extra: {extra})"
            )
        for query_id, query in queries.items():
            if query.category != reference[query_id].category:
                raise ValueError(
                    f"variant {variant.label!r}, query {query_id!r}: inconsistent category"
                )
        indexed[variant.label] = queries
    return indexed
