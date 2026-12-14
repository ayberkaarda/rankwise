from collections.abc import Sequence
from math import inf, nan
from sys import float_info
from typing import Protocol

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rankwise.search.fusion import Candidate, FusedHit, SideHit, rrf_fuse, weighted_fuse


class Fuser(Protocol):
    def __call__(
        self,
        keyword: Sequence[Candidate],
        vector: Sequence[Candidate],
        *,
        limit: int | None = None,
    ) -> list[FusedHit]: ...


FUSERS: tuple[Fuser, ...] = (rrf_fuse, weighted_fuse)

SIDE_SCORES = st.dictionaries(
    st.sampled_from(["a", "b", "c", "d", "e", "f"]),
    st.integers(min_value=-100, max_value=100),
)


def test_rrf_combines_ranks_and_keeps_raw_scores() -> None:
    keyword = [Candidate("keyword", 12), Candidate("shared", 3)]
    vector = [Candidate("shared", 0.75), Candidate("vector", 0.25)]

    hits = rrf_fuse(keyword, vector, k=1)

    assert [hit.key for hit in hits] == ["shared", "keyword", "vector"]
    assert [hit.rank for hit in hits] == [1, 2, 3]
    assert [hit.score for hit in hits] == pytest.approx([5 / 6, 1 / 2, 1 / 3])
    assert hits[0].keyword == SideHit(rank=2, score=3, contribution=1 / 3)
    assert hits[0].vector == SideHit(rank=1, score=0.75, contribution=1 / 2)
    assert hits[1].vector is None
    assert hits[2].keyword is None


def test_rrf_breaks_ties_by_key_and_limits_after_fusion() -> None:
    keyword = [Candidate("z", 3), Candidate("a", 2)]
    vector = [Candidate("a", 8), Candidate("z", 7)]

    assert [hit.key for hit in rrf_fuse(keyword, vector)] == ["a", "z"]
    (hit,) = rrf_fuse(keyword, vector, limit=1)
    assert (hit.key, hit.rank) == ("a", 1)
    assert hit.score == pytest.approx(123 / 3782)
    assert hit.keyword == SideHit(2, 2, 1 / 62)
    assert hit.vector == SideHit(1, 8, 1 / 61)


def test_weighted_fusion_combines_min_max_scores() -> None:
    keyword = [Candidate("keyword", 8), Candidate("shared", 4), Candidate("low", 0)]
    vector = [Candidate("shared", 10), Candidate("vector", 6), Candidate("low", 2)]

    assert weighted_fuse(keyword, vector, alpha=0.75) == [
        FusedHit("shared", 0.875, 1, SideHit(2, 4, 0.125), SideHit(1, 10, 0.75)),
        FusedHit("vector", 0.375, 2, None, SideHit(2, 6, 0.375)),
        FusedHit("keyword", 0.25, 3, SideHit(1, 8, 0.25), None),
        FusedHit("low", 0.0, 4, SideHit(3, 0, 0.0), SideHit(3, 2, 0.0)),
    ]


def test_weighted_constant_sides_use_full_weight_and_break_ties_by_key() -> None:
    keyword = [Candidate("z", -5), Candidate("a", -5)]
    vector = [Candidate("b", 12)]

    assert weighted_fuse(keyword, vector, limit=2) == [
        FusedHit("a", 0.5, 1, SideHit(2, -5, 0.5), None),
        FusedHit("b", 0.5, 2, None, SideHit(1, 12, 0.5)),
    ]
    assert weighted_fuse(keyword, vector, alpha=0, limit=1)[0].key == "a"
    assert weighted_fuse(keyword, vector, alpha=1, limit=1)[0].key == "b"


def test_weighted_normalization_handles_extreme_finite_scores() -> None:
    candidates = [
        Candidate("positive", float_info.max),
        Candidate("zero", 0),
        Candidate("negative", -float_info.max),
    ]

    assert [hit.score for hit in weighted_fuse([], candidates, alpha=1)] == [1.0, 0.5, 0.0]


@pytest.mark.parametrize("fuse", FUSERS)
def test_fusion_of_empty_sides(fuse: Fuser) -> None:
    assert fuse([], []) == []


@pytest.mark.parametrize("fuse", FUSERS)
def test_duplicate_keys_are_rejected_on_either_side(fuse: Fuser) -> None:
    duplicates = [Candidate("a", 2), Candidate("a", 1)]

    with pytest.raises(ValueError, match="duplicate"):
        fuse(duplicates, [])
    with pytest.raises(ValueError, match="duplicate"):
        fuse([], duplicates)


@pytest.mark.parametrize("fuse", FUSERS)
@pytest.mark.parametrize("score", [inf, -inf, nan])
def test_nonfinite_scores_are_rejected_on_either_side(fuse: Fuser, score: float) -> None:
    with pytest.raises(ValueError, match="finite"):
        fuse([Candidate("a", score)], [])
    with pytest.raises(ValueError, match="finite"):
        fuse([], [Candidate("a", score)])


@pytest.mark.parametrize("limit", [0, -1])
def test_invalid_limits_are_rejected(limit: int) -> None:
    with pytest.raises(ValueError, match="limit"):
        rrf_fuse([], [], limit=limit)
    with pytest.raises(ValueError, match="limit"):
        weighted_fuse([], [], limit=limit)


@pytest.mark.parametrize("k", [0, -1])
def test_rrf_rejects_nonpositive_k(k: int) -> None:
    with pytest.raises(ValueError, match="k must"):
        rrf_fuse([], [], k=k)


@pytest.mark.parametrize("alpha", [-0.1, 1.1, nan, inf, -inf])
def test_weighted_fusion_rejects_invalid_alpha(alpha: float) -> None:
    with pytest.raises(ValueError, match="alpha"):
        weighted_fuse([], [], alpha=alpha)


def _ranked(scores: dict[str, int]) -> list[Candidate]:
    return sorted(
        (Candidate(key, value) for key, value in scores.items()),
        key=lambda candidate: (-candidate.score, candidate.key),
    )


@given(keyword=SIDE_SCORES, vector=SIDE_SCORES, limit=st.integers(min_value=1, max_value=8))
def test_fusion_orders_the_union_and_limits_its_prefix(
    keyword: dict[str, int], vector: dict[str, int], limit: int
) -> None:
    keyword_candidates, vector_candidates = _ranked(keyword), _ranked(vector)
    for fuse in FUSERS:
        hits = fuse(keyword_candidates, vector_candidates)
        assert len(hits) == len(keyword.keys() | vector.keys())
        assert {hit.key for hit in hits} == keyword.keys() | vector.keys()
        assert [hit.rank for hit in hits] == list(range(1, len(hits) + 1))
        assert hits == sorted(hits, key=lambda hit: (-hit.score, hit.key))
        assert fuse(keyword_candidates, vector_candidates, limit=limit) == hits[:limit]
        for hit in hits:
            assert hit.score == sum(
                side.contribution for side in (hit.keyword, hit.vector) if side is not None
            )


@given(keyword=SIDE_SCORES, vector=SIDE_SCORES)
def test_rrf_depends_only_on_side_ranks(keyword: dict[str, int], vector: dict[str, int]) -> None:
    keyword_candidates, vector_candidates = _ranked(keyword), _ranked(vector)
    original = rrf_fuse(keyword_candidates, vector_candidates)
    rescored = rrf_fuse(
        [Candidate(candidate.key, -rank) for rank, candidate in enumerate(keyword_candidates)],
        [Candidate(candidate.key, -rank) for rank, candidate in enumerate(vector_candidates)],
    )

    assert [(hit.key, hit.score) for hit in original] == [(hit.key, hit.score) for hit in rescored]


@given(keyword=SIDE_SCORES, vector=SIDE_SCORES)
def test_weighted_fusion_is_invariant_to_positive_affine_score_changes(
    keyword: dict[str, int], vector: dict[str, int]
) -> None:
    original = weighted_fuse(_ranked(keyword), _ranked(vector), alpha=0.25)
    rescaled = weighted_fuse(
        _ranked({key: 3 * score - 11 for key, score in keyword.items()}),
        _ranked({key: 2 * score + 13 for key, score in vector.items()}),
        alpha=0.25,
    )

    assert [(hit.key, hit.score) for hit in original] == [(hit.key, hit.score) for hit in rescaled]
