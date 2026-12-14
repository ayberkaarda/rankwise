from math import inf, nan
from sys import float_info

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rankwise.evaluation.metrics import (
    first_relevant_rank,
    mean,
    ndcg_at_k,
    percentile,
    recall_at_k,
    reciprocal_rank_at_k,
)

KEYS = st.sampled_from(["a", "b", "c", "d", "e", "f"])


def test_repeated_relevant_keys_use_positions_but_earn_credit_once() -> None:
    retrieved = ["a", "a", "b"]
    relevant = ["a", "b", "b"]

    assert recall_at_k(retrieved, relevant, 2) == 0.5
    assert recall_at_k(retrieved, relevant, 3) == 1.0
    assert ndcg_at_k(retrieved, relevant, 2) == pytest.approx(1 / 1.6309297535714575)
    assert ndcg_at_k(retrieved, relevant, 3) == pytest.approx(1.5 / 1.6309297535714575)


def test_first_relevant_rank_uses_original_positions() -> None:
    retrieved = ["noise", "noise", "good"]
    relevant = {"good"}

    assert first_relevant_rank(retrieved, relevant) == 3
    assert reciprocal_rank_at_k(retrieved, relevant, 2) == 0.0
    assert reciprocal_rank_at_k(retrieved, relevant, 3) == 1 / 3
    assert ndcg_at_k(retrieved, relevant, 3) == 0.5


def test_ideal_gain_accounts_for_relevant_keys_missing_from_short_results() -> None:
    assert ndcg_at_k(["a"], {"a", "b", "c"}, 3) == pytest.approx(1 / 2.1309297535714575)


@pytest.mark.parametrize("retrieved", [[], ["unrelated"]])
def test_metrics_when_no_relevant_key_is_retrieved(retrieved: list[str]) -> None:
    relevant = {"good"}

    assert first_relevant_rank(retrieved, relevant) is None
    assert recall_at_k(retrieved, relevant, 10) == 0.0
    assert reciprocal_rank_at_k(retrieved, relevant, 10) == 0.0
    assert ndcg_at_k(retrieved, relevant, 10) == 0.0


def test_queries_require_relevant_keys() -> None:
    with pytest.raises(ValueError, match="relevant"):
        recall_at_k(["a"], [], 5)
    with pytest.raises(ValueError, match="relevant"):
        reciprocal_rank_at_k(["a"], [], 5)
    with pytest.raises(ValueError, match="relevant"):
        ndcg_at_k(["a"], [], 5)
    with pytest.raises(ValueError, match="relevant"):
        first_relevant_rank(["a"], [])


@pytest.mark.parametrize("k", [0, -1])
def test_metrics_reject_nonpositive_cutoffs(k: int) -> None:
    for metric in (recall_at_k, reciprocal_rank_at_k, ndcg_at_k):
        with pytest.raises(ValueError, match="k must"):
            metric([], {"a"}, k)


def test_mean_accepts_an_iterable() -> None:
    assert mean(iter([3, -1, 4])) == 2.0


@pytest.mark.parametrize(
    ("p", "expected"),
    [(0, 11), (25, 18.5), (50, 26), (95, 39.5), (100, 41)],
)
def test_percentile_interpolates_unsorted_values(p: float, expected: float) -> None:
    values = [41, 11, 31, 21]

    assert percentile(values, p) == pytest.approx(expected)
    assert values == [41, 11, 31, 21]


def test_percentile_handles_constant_values_and_extreme_finite_endpoints() -> None:
    assert percentile([3, 3], 1) == 3
    assert percentile([-float_info.max, float_info.max], 50) == 0.0


def test_summary_statistics_handle_singletons_and_reject_empty_samples() -> None:
    assert mean([7.5]) == 7.5
    assert percentile([7.5], 95) == 7.5
    with pytest.raises(ValueError, match="at least one data point"):
        mean([])
    with pytest.raises(ValueError, match="at least one value"):
        percentile([], 50)


@pytest.mark.parametrize("p", [-1, 101, nan, inf, -inf])
def test_percentile_rejects_out_of_range_values(p: float) -> None:
    with pytest.raises(ValueError, match="between"):
        percentile([1], p)


@given(
    retrieved=st.lists(KEYS),
    relevant=st.sets(KEYS, min_size=1),
    k=st.integers(min_value=1, max_value=20),
)
def test_metrics_are_bounded_and_recall_and_reciprocal_rank_are_monotonic(
    retrieved: list[str], relevant: set[str], k: int
) -> None:
    assert 0 <= recall_at_k(retrieved, relevant, k) <= recall_at_k(retrieved, relevant, k + 1) <= 1
    assert (
        0
        <= reciprocal_rank_at_k(retrieved, relevant, k)
        <= reciprocal_rank_at_k(retrieved, relevant, k + 1)
        <= 1
    )
    assert 0 <= ndcg_at_k(retrieved, relevant, k) <= 1


@given(relevant=st.sets(KEYS, min_size=1), k=st.integers(min_value=1, max_value=10))
def test_ideal_order_has_perfect_ndcg_and_reciprocal_rank(relevant: set[str], k: int) -> None:
    retrieved = sorted(relevant)

    assert ndcg_at_k(retrieved, relevant, k) == 1.0
    assert reciprocal_rank_at_k(retrieved, relevant, k) == 1.0


@given(
    values=st.lists(st.integers(min_value=-1000, max_value=1000), min_size=1),
    p=st.integers(min_value=0, max_value=100),
    q=st.integers(min_value=0, max_value=100),
)
def test_percentiles_are_monotonic_and_stay_within_sample_bounds(
    values: list[int], p: int, q: int
) -> None:
    lower = percentile(values, min(p, q))
    upper = percentile(values, max(p, q))
    assert min(values) <= lower <= upper <= max(values)
