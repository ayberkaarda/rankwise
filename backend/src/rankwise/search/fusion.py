"""Combine ranked keyword and vector candidates with per-side explanations."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from math import inf, isfinite


@dataclass(frozen=True, slots=True)
class Candidate:
    key: str
    score: float


@dataclass(frozen=True, slots=True)
class SideHit:
    rank: int
    score: float
    contribution: float


@dataclass(frozen=True, slots=True)
class FusedHit:
    key: str
    score: float
    rank: int
    keyword: SideHit | None
    vector: SideHit | None


def rrf_fuse(
    keyword: Sequence[Candidate],
    vector: Sequence[Candidate],
    *,
    k: int = 60,
    limit: int | None = None,
) -> list[FusedHit]:
    """Fuse best-first candidates by summing their reciprocal rank contributions."""
    if not 0 < k < inf:
        raise ValueError("k must be finite and positive")
    _validate_inputs(keyword, vector, limit)
    keyword_hits = _side_hits(keyword, (1 / (k + rank) for rank in range(1, len(keyword) + 1)))
    vector_hits = _side_hits(vector, (1 / (k + rank) for rank in range(1, len(vector) + 1)))
    return _fuse(keyword_hits, vector_hits, limit)


def weighted_fuse(
    keyword: Sequence[Candidate],
    vector: Sequence[Candidate],
    *,
    alpha: float = 0.5,
    limit: int | None = None,
) -> list[FusedHit]:
    """Fuse best-first candidates using min-max scores and vector weight alpha."""
    if not 0 <= alpha <= 1:
        raise ValueError("alpha must be between 0 and 1")
    _validate_inputs(keyword, vector, limit)
    keyword_hits = _side_hits(keyword, ((1 - alpha) * score for score in _min_max(keyword)))
    vector_hits = _side_hits(vector, (alpha * score for score in _min_max(vector)))
    return _fuse(keyword_hits, vector_hits, limit)


def _validate_inputs(
    keyword: Sequence[Candidate], vector: Sequence[Candidate], limit: int | None
) -> None:
    if limit is not None and limit < 1:
        raise ValueError("limit must be at least 1")
    for candidates in (keyword, vector):
        seen: set[str] = set()
        for candidate in candidates:
            if candidate.key in seen:
                raise ValueError(f"duplicate candidate key on one side: {candidate.key!r}")
            if not isfinite(candidate.score):
                raise ValueError(f"score must be finite for candidate {candidate.key!r}")
            seen.add(candidate.key)


def _side_hits(
    candidates: Sequence[Candidate], contributions: Iterable[float]
) -> dict[str, SideHit]:
    return {
        candidate.key: SideHit(rank, candidate.score, contribution)
        for rank, (candidate, contribution) in enumerate(
            zip(candidates, contributions, strict=True), start=1
        )
    }


def _min_max(candidates: Sequence[Candidate]) -> Iterable[float]:
    if not candidates:
        return
    low = min(candidate.score for candidate in candidates)
    high = max(candidate.score for candidate in candidates)
    if low == high:
        yield from (1.0 for _ in candidates)
        return
    # Halving before subtraction keeps the span of extreme finite scores representable.
    scale = 1.0 if isfinite(high - low) else 0.5
    low *= scale
    span = high * scale - low
    yield from ((candidate.score * scale - low) / span for candidate in candidates)


def _fuse(
    keyword: dict[str, SideHit], vector: dict[str, SideHit], limit: int | None
) -> list[FusedHit]:
    scores = {key: hit.contribution for key, hit in keyword.items()}
    for key, hit in vector.items():
        scores[key] = scores.get(key, 0.0) + hit.contribution
    keys = sorted(scores, key=lambda key: (-scores[key], key))
    return [
        FusedHit(key, scores[key], rank, keyword.get(key), vector.get(key))
        for rank, key in enumerate(keys[:limit], start=1)
    ]
