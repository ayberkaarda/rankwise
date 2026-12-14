"""Ranked candidate lists of the keyword and the vector side."""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, Float, Select, cast, func, select
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.ext.asyncio import AsyncConnection

from rankwise.db.models import Chunk
from rankwise.embedding import FloatArray
from rankwise.search.fusion import Candidate
from rankwise.search.models import SearchConfig

# The same order as _candidate_key, so that the cut-off in SQL is deterministic too.
_KEY_ORDER = (
    Chunk.chunk_key.collate("C"),
    Chunk.source_id,
    Chunk.chunk_strategy.collate("C"),
)


@dataclass(frozen=True, slots=True)
class CandidateList:
    """Best-first candidates of one side, and the chunk id behind each candidate key."""

    candidates: list[Candidate]
    chunk_ids: dict[str, int]


async def keyword_candidates(
    connection: AsyncConnection, match: str, rank: str, config: SearchConfig
) -> CandidateList:
    rows = await connection.execute(keyword_statement(match, rank, config))
    return _rank([(row.id, _candidate_key(row), row.score) for row in rows], config.candidates)


async def vector_candidates(
    connection: AsyncConnection, embedding: FloatArray, required: str | None, config: SearchConfig
) -> CandidateList:
    """Return the nearest chunks that satisfy the tsquery `required`.

    Chunks at exactly the same distance are ordered by key. With the index that is approximate at
    the cut-off: a group of equally near chunks that continues after the ef_search rows read may
    lose a chunk with a smaller key.
    """
    statement = vector_statement(embedding, required, config)
    rows = (await connection.execute(statement)).all()
    if len(rows) < config.candidates:
        # Either there are no more chunks or the index scan reached hnsw.max_scan_tuples.
        statement = vector_statement(embedding, required, config, exact=True)
        rows = (await connection.execute(statement)).all()
    return _rank(
        [(row.id, _candidate_key(row), 1.0 - row.distance) for row in rows], config.candidates
    )


def keyword_statement(
    match: str, rank: str, config: SearchConfig
) -> Select[int, str, uuid.UUID, str, float]:
    score = cast(func.ts_rank_cd(Chunk.tsv, cast(rank, TSQUERY)), Float).label("score")
    return (
        _searchable(score, config)
        .where(Chunk.tsv.bool_op("@@")(cast(match, TSQUERY)))
        .order_by(score.desc(), *_KEY_ORDER)
        .limit(config.candidates)
    )


def vector_statement(
    embedding: FloatArray, required: str | None, config: SearchConfig, *, exact: bool = False
) -> Select[int, str, uuid.UUID, str, float]:
    """Select the nearest chunks, through the HNSW index if the planner agrees.

    That form returns up to ef_search rows in approximate order, which is more than needed to settle
    most ties at the cut-off. `exact` computes every distance and returns exactly the candidates.
    """
    distance = Chunk.embedding.cosine_distance(embedding).label("distance")
    statement = _searchable(distance, config)
    if required is not None:
        statement = statement.where(Chunk.tsv.bool_op("@@")(cast(required, TSQUERY)))
    # The index can only serve an order by the bare distance.
    if exact:
        return statement.order_by(distance.element + 0, *_KEY_ORDER).limit(config.candidates)
    return statement.order_by(distance.element).limit(config.ef_search)


def _searchable(
    value: ColumnElement[float], config: SearchConfig
) -> Select[int, str, uuid.UUID, str, float]:
    # Whatever is stored is searched. The status of a source is about its latest ingestion, and that
    # replaces the chunks in one transaction, so they are complete before, during and after it.
    statement = select(Chunk.id, Chunk.chunk_key, Chunk.source_id, Chunk.chunk_strategy, value)
    if config.source_id is not None:
        statement = statement.where(Chunk.source_id == config.source_id)
    return statement


def _candidate_key(row: Any) -> str:
    """Identify a chunk across sources in a way that sorts by chunk key first."""
    return f"{row.chunk_key}\0{row.source_id}\0{row.chunk_strategy}"


def _rank(rows: list[tuple[int, str, float]], limit: int) -> CandidateList:
    best = sorted(rows, key=lambda row: (-row[2], row[1]))[:limit]
    return CandidateList(
        [Candidate(key, score) for _, key, score in best],
        {key: chunk_id for chunk_id, key, _ in best},
    )
