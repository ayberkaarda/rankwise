"""The retrieval settings that an experiment compares."""

import uuid
from collections.abc import Sequence
from typing import Annotated, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from rankwise.search.models import MAX_EF_SEARCH, FusionMethod, SearchConfig, SearchMode

# Metrics look at the first ten results, so fewer candidates would cut them off.
RESULTS = 10
MAX_VARIANTS = 12
MAX_RRF_K = 10_000

DEFAULT_EXPERIMENT = "Keyword, vector and hybrid"


def _printable(text: str) -> str:
    if not text.isprintable():
        raise ValueError("must consist of printable characters")
    return text


type Title = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(_printable),
]


class VariantConfig(BaseModel):
    """Settings that the mode does not use are null, whatever was sent for them."""

    model_config = ConfigDict(extra="forbid")

    mode: SearchMode
    fusion: FusionMethod | None = None
    alpha: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    rrf_k: int | None = Field(default=None, ge=1, le=MAX_RRF_K)
    candidates: int = Field(default=50, ge=RESULTS, le=MAX_EF_SEARCH)
    ef_search: int | None = Field(default=None, ge=1, le=MAX_EF_SEARCH)

    @model_validator(mode="after")
    def _complete(self) -> Self:
        """Fill in the defaults of the search and drop what has no effect."""
        default = SearchConfig()
        hybrid = self.mode is SearchMode.HYBRID
        self.fusion = (self.fusion or default.fusion) if hybrid else None
        if self.fusion is not FusionMethod.WEIGHTED:
            self.alpha = None
        elif self.alpha is None:
            self.alpha = default.alpha
        if self.fusion is not FusionMethod.RRF:
            self.rrf_k = None
        elif self.rrf_k is None:
            self.rrf_k = default.rrf_k
        if self.mode is SearchMode.KEYWORD:
            self.ef_search = None
            return self
        if self.ef_search is None:
            self.ef_search = default.ef_search
        if self.ef_search < self.candidates:
            raise ValueError("ef_search must be at least as large as candidates")
        return self

    def search_config(self, source_id: uuid.UUID) -> SearchConfig:
        default = SearchConfig()
        return SearchConfig(
            mode=self.mode,
            fusion=self.fusion or default.fusion,
            alpha=default.alpha if self.alpha is None else self.alpha,
            rrf_k=self.rrf_k or default.rrf_k,
            candidates=self.candidates,
            # Keyword search ignores it, but it must not be below the candidates.
            ef_search=self.ef_search or self.candidates,
            source_id=source_id,
        )


class Variant(VariantConfig):
    label: Annotated[Title, Field(max_length=60)]

    def config(self) -> VariantConfig:
        return VariantConfig.model_validate(self.model_dump(exclude={"label"}))


def check_unique_labels(variants: Sequence[Variant]) -> Sequence[Variant]:
    labels = [variant.label for variant in variants]
    if duplicates := sorted({label for label in labels if labels.count(label) > 1}):
        raise ValueError(f"labels must be unique: {', '.join(duplicates)}")
    return variants


# Fixed before any result was seen. Never change them because of one.
DEFAULT_VARIANTS = (
    Variant(label="Keyword", mode=SearchMode.KEYWORD),
    Variant(label="Vector", mode=SearchMode.VECTOR),
    Variant(label="Hybrid RRF", mode=SearchMode.HYBRID, fusion=FusionMethod.RRF, rrf_k=60),
    *(
        Variant(
            label=f"Hybrid weighted {alpha}",
            mode=SearchMode.HYBRID,
            fusion=FusionMethod.WEIGHTED,
            alpha=alpha,
        )
        for alpha in (0.3, 0.5, 0.7)
    ),
)
