from collections import Counter
from itertools import pairwise

import pytest

from rankwise.evaluation.runner import TIMING_PASSES
from rankwise.evaluation.schedule import variant_order
from rankwise.evaluation.variants import DEFAULT_VARIANTS, MAX_VARIANTS

DEMO_QUERIES = 53


def _orders(variants: int, queries: int) -> dict[tuple[int, int], tuple[int, ...]]:
    """The timing passes only. Pass 0 is the quality pass, whose latencies are not used."""
    return {
        (query, number): variant_order(variants, query=query, number=number, passes=TIMING_PASSES)
        for number in range(1, TIMING_PASSES + 1)
        for query in range(queries)
    }


def _spread(counts: Counter[tuple[int, int]], possible: int) -> int:
    """The difference between the most and the least frequent of all possible pairs."""
    return max(counts.values()) - (min(counts.values()) if len(counts) == possible else 0)


def test_the_demo_variants_follow_each_other_equally_often() -> None:
    variants = len(DEFAULT_VARIANTS)
    assert variants == 6
    orders = _orders(variants, DEMO_QUERIES).values()

    places = Counter((place, v) for order in orders for place, v in enumerate(order))
    pairs = Counter(pair for order in orders for pair in pairwise(order))

    # 265 orders: a variant takes each of 6 places, and follows each of 5 others, 44 or 45 times.
    assert _spread(places, variants * variants) <= 1
    assert _spread(pairs, variants * (variants - 1)) <= 1
    assert set(pairs.values()) <= {44, 45}


def test_a_variant_never_follows_the_same_one_twice_on_the_same_query() -> None:
    variants = len(DEFAULT_VARIANTS)
    orders = _orders(variants, DEMO_QUERIES)

    for query in range(DEMO_QUERIES):
        pairs = Counter(
            pair
            for number in range(1, TIMING_PASSES + 1)
            for pair in pairwise(orders[query, number])
        )
        assert set(pairs.values()) == {1}


@pytest.mark.parametrize("variants", range(1, MAX_VARIANTS + 1))
def test_any_number_of_variants_is_balanced(variants: int) -> None:
    orders = _orders(variants, 2 * MAX_VARIANTS).values()

    assert all(sorted(order) == list(range(variants)) for order in orders)
    places = Counter((place, v) for order in orders for place, v in enumerate(order))
    assert _spread(places, variants * variants) <= 2
    pairs = Counter(pair for order in orders for pair in pairwise(order))
    if variants > 1:
        assert _spread(pairs, variants * (variants - 1)) <= 2


def test_the_schedule_is_always_the_same() -> None:
    assert _orders(6, 4) == _orders(6, 4)
    assert [variant_order(6, query=q, number=0, passes=5) for q in range(2)] == [
        (0, 5, 1, 4, 2, 3),
        (1, 0, 2, 5, 3, 4),
    ]
