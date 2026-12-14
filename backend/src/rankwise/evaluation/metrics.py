"""Binary-relevance retrieval metrics and summary statistics."""

from collections.abc import Iterable
from itertools import islice
from math import ceil, fsum, log2
from statistics import mean as arithmetic_mean
from sys import maxsize


def recall_at_k(retrieved: Iterable[str], relevant: Iterable[str], k: int) -> float:
    """Return the fraction of relevant keys found in the first k positions."""
    relevant_keys = _relevant_keys(relevant)
    return len(relevant_keys.intersection(_top_k(retrieved, k))) / len(relevant_keys)


def reciprocal_rank_at_k(retrieved: Iterable[str], relevant: Iterable[str], k: int) -> float:
    """Return the reciprocal of the first relevant rank within the cutoff."""
    rank = first_relevant_rank(_top_k(retrieved, k), relevant)
    return 0.0 if rank is None else 1 / rank


def ndcg_at_k(retrieved: Iterable[str], relevant: Iterable[str], k: int) -> float:
    """Return binary nDCG, awarding gain only to each key's first occurrence."""
    top = _top_k(retrieved, k)
    remaining = _relevant_keys(relevant)
    ideal_gain = fsum(1 / log2(rank + 1) for rank in range(1, min(k, len(remaining)) + 1))
    gains: list[float] = []
    for rank, key in enumerate(top, start=1):
        if key in remaining:
            gains.append(1 / log2(rank + 1))
            remaining.remove(key)
    return fsum(gains) / ideal_gain


def first_relevant_rank(retrieved: Iterable[str], relevant: Iterable[str]) -> int | None:
    """Return the one-based rank of the first relevant key, if present."""
    relevant_keys = _relevant_keys(relevant)
    return next((rank for rank, key in enumerate(retrieved, start=1) if key in relevant_keys), None)


def mean(values: Iterable[float]) -> float:
    """Return the arithmetic mean of a non-empty sample."""
    return float(arithmetic_mean(values))


def percentile(values: Iterable[float], p: float) -> float:
    """Return the percentile on a 0-100 scale using linear interpolation."""
    if not 0 <= p <= 100:
        raise ValueError("p must be between 0 and 100")
    ordered = sorted(values)
    if not ordered:
        raise ValueError("percentile requires at least one value")
    position = (len(ordered) - 1) * (p / 100)
    lower, upper = int(position), ceil(position)
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    low, high = ordered[lower], ordered[upper]
    if low < 0 < high:
        return (1 - fraction) * low + fraction * high
    return low + fraction * (high - low)


def _top_k(retrieved: Iterable[str], k: int) -> Iterable[str]:
    if k < 1:
        raise ValueError("k must be at least 1")
    return islice(retrieved, min(k, maxsize))


def _relevant_keys(relevant: Iterable[str]) -> set[str]:
    keys = set(relevant)
    if not keys:
        raise ValueError("at least one relevant key is required")
    return keys
