import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from rankwise.evaluation.variants import DEFAULT_VARIANTS, Variant, check_unique_labels

NULLS = {"fusion": None, "alpha": None, "rrf_k": None, "ef_search": None}
RRF = NULLS | {"fusion": "rrf", "rrf_k": 60, "ef_search": 100}


@pytest.mark.parametrize(
    ("sent", "stored"),
    [
        ({"mode": "keyword"}, NULLS),
        ({"mode": "vector"}, NULLS | {"ef_search": 100}),
        ({"mode": "hybrid"}, RRF),
        ({"mode": "hybrid", "alpha": 0.2}, RRF),
        (
            {"mode": "hybrid", "fusion": "weighted"},
            NULLS | {"fusion": "weighted", "alpha": 0.5, "ef_search": 100},
        ),
        # Zero is a setting, not a missing one.
        (
            {"mode": "hybrid", "fusion": "weighted", "alpha": 0, "ef_search": 50},
            NULLS | {"fusion": "weighted", "alpha": 0.0, "ef_search": 50},
        ),
        (
            {"mode": "keyword", "fusion": "weighted", "alpha": 0.2, "rrf_k": 5, "ef_search": 20},
            NULLS,
        ),
    ],
)
def test_unused_settings_are_null_and_missing_ones_filled_in(
    sent: dict[str, Any], stored: dict[str, Any]
) -> None:
    variant = Variant.model_validate({"label": " a "} | sent)

    expected = {"mode": sent["mode"], "candidates": 50} | stored
    assert variant.config().model_dump(mode="json") == expected
    assert variant.label == "a"
    # What is stored has to load as the same variant.
    assert Variant.model_validate(variant.model_dump(mode="json")) == variant


@pytest.mark.parametrize(
    "settings",
    [
        {"label": " "},
        {"label": "x" * 61},
        {"label": "a\0b"},
        {"mode": "other"},
        {"fusion": "weighted", "alpha": 1.01},
        {"fusion": "weighted", "alpha": float("nan")},
        {"rrf_k": 0},
        {"rrf_k": 10_001},
        {"candidates": 9},
        {"candidates": 1001, "ef_search": 1001},
        {"candidates": 101},
        {"candidates": 60, "ef_search": 59},
        {"ef_search": 1001},
        {"reranker": "x"},
    ],
)
def test_invalid_settings_are_refused(settings: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Variant.model_validate({"label": "a", "mode": "hybrid"} | settings)


def test_keyword_search_is_not_limited_by_ef_search() -> None:
    variant = Variant.model_validate({"label": "a", "mode": "keyword", "candidates": 1000})

    assert variant.search_config(uuid.uuid4()).candidates == 1000


def test_labels_must_differ() -> None:
    with pytest.raises(ValueError, match="unique: Vector"):
        check_unique_labels([*DEFAULT_VARIANTS, DEFAULT_VARIANTS[1]])


def test_default_variants_are_those_fixed_before_the_first_run() -> None:
    configs = [variant.model_dump(mode="json", exclude={"label"}) for variant in DEFAULT_VARIANTS]
    weighted = {"mode": "hybrid", "fusion": "weighted", "rrf_k": None}
    shared = {"candidates": 50, "ef_search": 100}

    assert configs == [
        NULLS | {"mode": "keyword", "candidates": 50},
        NULLS | {"mode": "vector"} | shared,
        RRF | {"mode": "hybrid"} | shared,
        *(weighted | {"alpha": alpha} | shared for alpha in (0.3, 0.5, 0.7)),
    ]
