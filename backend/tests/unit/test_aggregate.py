from dataclasses import replace

import pytest

from rankwise.evaluation.aggregate import (
    CategoryAggregate,
    QueryMeasurement,
    VariantMeasurements,
    aggregate,
    paired_bootstrap_ndcg,
)

_HYBRID = VariantMeasurements(
    "hybrid",
    "hybrid",
    (
        QueryMeasurement("q1", "docs", 0.5, 1.0, 0.5, 0.75, (40.0, 10.0)),
        QueryMeasurement("q2", "identifier", 0.0, 0.5, 0.125, 0.25, (20.0,)),
        QueryMeasurement("q3", "docs", 1.0, 1.0, 1.0, 1.0, (30.0,)),
    ),
)
_KEYWORD = VariantMeasurements(
    "keyword",
    "keyword",
    (
        QueryMeasurement("q1", "docs", 0.0, 0.0, 0.0, 0.0, (15.0,)),
        QueryMeasurement("q2", "identifier", 0.0, 0.5, 0.125, 0.25, (5.0,)),
        QueryMeasurement("q3", "docs", 0.5, 1.0, 0.5, 0.75, (10.0,)),
    ),
)
_VECTOR = VariantMeasurements(
    "vector",
    "vector",
    (
        QueryMeasurement("q1", "docs", 0.0, 0.0, 0.0, 0.0, (10.0,)),
        QueryMeasurement("q2", "identifier", 0.0, 0.0, 0.0, 0.0, (12.0,)),
        QueryMeasurement("q3", "docs", 0.5, 1.0, 0.5, 0.75, (8.0,)),
    ),
)


def test_aggregates_metrics_latency_categories_and_comparisons() -> None:
    result = aggregate([_HYBRID, _VECTOR, _KEYWORD])
    hybrid, vector, keyword = result.variants

    assert result.best_variant == "hybrid"
    assert result.baseline == "keyword"
    assert hybrid.label == "hybrid"
    assert hybrid.metrics == pytest.approx(
        {"recall@5": 0.5, "recall@10": 5 / 6, "mrr@10": 13 / 24, "ndcg@10": 2 / 3}
    )
    assert hybrid.latency_ms == pytest.approx({"p50": 25, "p95": 38.5})
    assert keyword.metrics["ndcg@10"] == pytest.approx(1 / 3)
    assert vector.metrics["ndcg@10"] == 0.25
    assert result.by_category == (
        CategoryAggregate(
            "docs",
            2,
            {
                "hybrid": {"ndcg@10": 0.875},
                "vector": {"ndcg@10": 0.375},
                "keyword": {"ndcg@10": 0.375},
            },
        ),
        CategoryAggregate(
            "identifier",
            1,
            {
                "hybrid": {"ndcg@10": 0.25},
                "vector": {"ndcg@10": 0.0},
                "keyword": {"ndcg@10": 0.25},
            },
        ),
    )
    assert keyword.comparison is None
    assert hybrid.comparison is not None
    assert hybrid.comparison["baseline"] == "keyword"
    assert hybrid.comparison["metric"] == "ndcg@10"
    assert hybrid.comparison["delta"] == pytest.approx(1 / 3)
    # All-zero and all-0.75 resamples each have probability 1/27, beyond the 2.5% tails.
    assert hybrid.comparison["ci_low"] == 0.0
    assert hybrid.comparison["ci_high"] == 0.75
    assert vector.comparison is not None
    assert vector.comparison["delta"] == pytest.approx(-1 / 12)


def test_numerical_ties_break_by_label_for_winner_and_baseline() -> None:
    variants = [
        replace(_KEYWORD, label="z-keyword"),
        replace(_KEYWORD, mode="hybrid", label="a-hybrid"),
        replace(_KEYWORD, mode="vector", label="b-vector"),
    ]
    for order in (variants, list(reversed(variants))):
        result = aggregate(order)
        assert result.best_variant == "a-hybrid"
        assert result.baseline == "b-vector"
        for variant in result.variants:
            comparison = variant.comparison
            if variant.label == "b-vector":
                assert comparison is None
            else:
                assert comparison == {
                    "baseline": "b-vector",
                    "metric": "ndcg@10",
                    "delta": 0.0,
                    "ci_low": 0.0,
                    "ci_high": 0.0,
                }


def test_a_single_query_gives_a_difference_without_an_interval() -> None:
    """Every resample would be that query again, which looks like certainty."""
    single = [replace(v, queries=v.queries[:1]) for v in (_HYBRID, _KEYWORD)]

    hybrid, _ = aggregate(single).variants

    assert hybrid.comparison == {
        "baseline": "keyword",
        "metric": "ndcg@10",
        "delta": 0.75,
        "ci_low": None,
        "ci_high": None,
    }


def test_hybrid_only_experiment_has_no_baseline() -> None:
    result = aggregate([_HYBRID])

    assert result.best_variant == "hybrid"
    assert result.baseline is None
    assert result.variants[0].comparison is None


def test_bootstrap_of_identical_scores_is_exactly_zero() -> None:
    scores = {"q1": 0.12, "q2": 1.0, "q3": 0.56}
    assert paired_bootstrap_ndcg(scores, dict(reversed(list(scores.items())))) == (0.0, 0.0)


def test_bootstrap_swapping_sides_negates_and_reverses_the_interval() -> None:
    left = {"q1": 0.25, "q2": 0.6, "q3": 1.0, "q4": 0.8, "q5": 0.35}
    right = {"q1": 0.5, "q2": 0.7, "q3": 0.0, "q4": 0.7, "q5": 0.15}
    low, high = paired_bootstrap_ndcg(left, right)

    assert low < 0 < high
    assert paired_bootstrap_ndcg(right, left) == pytest.approx((-high, -low))


def test_bootstrap_resamples_paired_queries() -> None:
    # Different scores across queries but the same paired improvement on each query.
    left = {"q1": 0.25, "q2": 0.75}
    right = {"q2": 0.5, "q1": 0.0}

    assert paired_bootstrap_ndcg(left, right) == (0.25, 0.25)


def test_aggregate_is_independent_of_query_order_within_each_variant() -> None:
    reordered = [
        replace(_HYBRID, queries=tuple(reversed(_HYBRID.queries))),
        replace(_KEYWORD, queries=(*_KEYWORD.queries[1:], _KEYWORD.queries[0])),
        _VECTOR,
    ]
    assert aggregate(reordered) == aggregate([_HYBRID, _KEYWORD, _VECTOR])


@pytest.mark.parametrize("queries", [(), _KEYWORD.queries[:-1]])
def test_variants_must_cover_the_same_queries(queries: tuple[QueryMeasurement, ...]) -> None:
    with pytest.raises(ValueError, match=r"variant 'keyword'.*same queries.*missing.*q3"):
        aggregate([_HYBRID, replace(_KEYWORD, queries=queries)])


def test_equal_query_counts_with_different_ids_are_rejected() -> None:
    queries = (*_KEYWORD.queries[:-1], replace(_KEYWORD.queries[-1], query_id="q4"))
    with pytest.raises(ValueError, match=r"same queries.*missing.*q3.*extra.*q4"):
        aggregate([_HYBRID, replace(_KEYWORD, queries=queries)])


def test_duplicate_variants_queries_and_category_mismatches_are_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate variant label 'hybrid'"):
        aggregate([_HYBRID, _HYBRID])
    with pytest.raises(ValueError, match="query 'q1': duplicate query ID"):
        aggregate([replace(_HYBRID, queries=(*_HYBRID.queries, _HYBRID.queries[0]))])
    queries = (replace(_KEYWORD.queries[0], category="mixed"), *_KEYWORD.queries[1:])
    with pytest.raises(ValueError, match="query 'q1': inconsistent category"):
        aggregate([_HYBRID, replace(_KEYWORD, queries=queries)])


def test_empty_experiments_and_unpaired_bootstraps_are_rejected() -> None:
    with pytest.raises(ValueError, match="at least one variant"):
        aggregate([])
    with pytest.raises(ValueError, match="at least one query"):
        aggregate([replace(_HYBRID, queries=())])
    with pytest.raises(ValueError, match="same non-empty query IDs"):
        paired_bootstrap_ndcg({}, {})
    with pytest.raises(ValueError, match="same non-empty query IDs"):
        paired_bootstrap_ndcg({"q1": 1.0}, {"q2": 1.0})
