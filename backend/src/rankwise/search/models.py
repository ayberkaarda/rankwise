"""Configuration and result of a search. The result has the shape of the HTTP response."""

import uuid
from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel, Field

from rankwise.db.models import ChunkKind

# The largest value that pgvector accepts for hnsw.ef_search.
MAX_EF_SEARCH = 1000


class SearchMode(StrEnum):
    KEYWORD = "keyword"
    VECTOR = "vector"
    HYBRID = "hybrid"


class FusionMethod(StrEnum):
    RRF = "rrf"
    WEIGHTED = "weighted"


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchConfig:
    """How to retrieve. Fusion settings matter in hybrid mode only.

    `alpha` is the weight of the vector side in weighted fusion, and `rrf_k` the constant of RRF.
    `candidates` is the number of hits taken from each side.
    """

    mode: SearchMode = SearchMode.HYBRID
    fusion: FusionMethod = FusionMethod.RRF
    alpha: float = 0.5
    rrf_k: int = 60
    candidates: int = 50
    ef_search: int = 100
    source_id: uuid.UUID | None = None

    def __post_init__(self) -> None:
        if not 0 <= self.alpha <= 1:
            raise ValueError("alpha must be between 0 and 1")
        if self.rrf_k < 1:
            raise ValueError("rrf_k must be at least 1")
        if not 1 <= self.candidates <= self.ef_search <= MAX_EF_SEARCH:
            raise ValueError(
                f"candidates and ef_search must satisfy 1 <= candidates <= ef_search"
                f" <= {MAX_EF_SEARCH}"
            )


class Timings(BaseModel):
    """Wall-clock milliseconds per stage, null for a stage that did not run.

    Keyword and vector are the retrieval statements, and explain loads the chunks of the results
    with their matched terms and spans. Keyword overlaps with embed and vector. Only total includes
    parsing the query and waiting for connections. The stages therefore do not add up to total.
    """

    embed: float | None = None
    keyword: float | None = None
    vector: float | None = None
    fuse: float | None = None
    explain: float | None = None
    total: float = 0.0


class KeywordExplanation(BaseModel):
    rank: int
    score: float = Field(description="ts_rank_cd of the chunk")
    contribution: float | None = Field(description="Addend of fused_score, null unless hybrid")


class VectorExplanation(BaseModel):
    rank: int
    similarity: float = Field(description="Cosine similarity to the query")
    contribution: float | None = Field(description="Addend of fused_score, null unless hybrid")


class Explanation(BaseModel):
    keyword: KeywordExplanation | None
    vector: VectorExplanation | None
    fused_score: float | None
    matched_terms: list[str] = Field(
        description="Words and phrases of the query, as typed, that occur in the chunk's header or "
        "text after stemming. Also filled when the chunk is not a keyword candidate."
    )
    matched_spans: list[tuple[int, int]] = Field(
        description="Occurrences of matched_terms in text, as UTF-16 code unit offsets"
    )


class SearchResult(BaseModel):
    rank: int
    chunk_key: str
    source_id: uuid.UUID
    source_name: str
    path: str
    lang: str | None
    symbol: str | None
    kind: ChunkKind
    start_line: int
    end_line: int
    text: str
    context_header: str
    score: float
    explain: Explanation


class SearchResponse(BaseModel):
    query: str
    mode: SearchMode
    fusion: FusionMethod | None
    k: int
    alpha: float | None
    rrf_k: int
    candidates: int
    timings_ms: Timings
    results: list[SearchResult]
