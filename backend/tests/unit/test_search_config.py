import math
from typing import Any

import pytest

from rankwise.config import Settings
from rankwise.search.models import SearchConfig


@pytest.mark.parametrize(
    "values",
    [
        {"alpha": -0.1},
        {"alpha": 1.1},
        {"alpha": math.nan},
        {"rrf_k": 0},
        {"candidates": 0},
        {"candidates": 101, "ef_search": 100},
        {"ef_search": 1001},
    ],
)
def test_invalid_config_is_rejected(values: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="must"):
        SearchConfig(**values)


def test_settings_cannot_ask_for_more_candidates_than_the_index_returns() -> None:
    with pytest.raises(ValueError, match="search_ef_search must not be smaller"):
        Settings(search_candidates=200, search_ef_search=100)
