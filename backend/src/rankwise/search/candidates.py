"""Ranked candidate lists of the keyword and the vector side."""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, Float, Select, cast, func, select
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.ext.asyncio import AsyncConnection

from rankwise.db.models import Chunk, Source, SourceStatus
from rankwise.embedding import FloatArray
from rankwise.search.fusion import Candidate
from rankwise.search.models import SearchConfig
from rankwise.search.query import KeywordQuery


@dataclass(frozen=True, slots=True)
class CandidateList:
    """Best-first candidates of one side, and the chunk id behind each candidate key."""

    candidates: list[Candidate]
    chunk_ids: dict[str, int]


async def keyword_candidates(
    connection: AsyncConnection, query: KeywordQuery, config: SearchConfig
) -> CandidateList:
    if query.match is None or query.rank is None:
        return CandidateList([], {})
    await _set_local(connection, plan_cache_mode="force_custom_plan")
    rows = await connection.execute(keyword_statement(query.match, query.rank, config))
    return _rank([(row.id, _candidate_key(row), row.score) for row in rows], config.candidates)


async def vector_candidates(
    connection: AsyncConnection, embedding: FloatArray, query: KeywordQuery, config: SearchConfig
) -> CandidateList:
    await _set_local(
        connection,
        plan_cache_mode="force_custom_plan",
        # Both are scoped to this transaction, so a pooled connection never keeps them.
        **{
            "hnsw.ef_search": str(config.ef_search),
            # Filters apply after the index scan. Without this, a selective filter would leave only
            # the few matching rows among the nearest ef_search.
            "hnsw.iterative_scan": "relaxed_order",
        },
    )
    statement = vector_statement(embedding, query.allowed, config)
    rows = (await connection.execute(statement)).all()
    if len(rows) < config.candidates:
        # Either there are no more chunks or the index scan reached hnsw.max_scan_tuples.
        statement = vector_statement(embedding, query.allowed, config, exact=True)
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
        .order_by(
            score.desc(),
            # The same order as _candidate_key, so that the cut-off is deterministic too.
            Chunk.chunk_key.collate("C"),
            Chunk.source_id,
            Chunk.chunk_strategy.collate("C"),
        )
        .limit(config.candidates)
    )


def vector_statement(
    embedding: FloatArray, allowed: str | None, config: SearchConfig, *, exact: bool = False
) -> Select[int, str, uuid.UUID, str, float]:
    """Select the nearest ef_search chunks, which is more than needed to settle ties at the cut-off.

    The order is only approximate with a relaxed index scan. `exact` computes every distance.
    """
    distance = Chunk.embedding.cosine_distance(embedding).label("distance")
    statement = _searchable(distance, config)
    if allowed is not None:
        statement = statement.where(Chunk.tsv.bool_op("@@")(cast(allowed, TSQUERY)))
    # The index can only serve an order by the bare distance.
    order = distance.element + 0 if exact else distance.element
    return statement.order_by(order).limit(config.ef_search)


def _searchable(
    value: ColumnElement[float], config: SearchConfig
) -> Select[int, str, uuid.UUID, str, float]:
    statement = (
        select(Chunk.id, Chunk.chunk_key, Chunk.source_id, Chunk.chunk_strategy, value)
        .join(Source, Source.id == Chunk.source_id)
        .where(Source.status == SourceStatus.READY)
    )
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


async def _set_local(connection: AsyncConnection, **settings: str) -> None:
    await connection.execute(
        select(*(func.set_config(name, value, True) for name, value in settings.items()))
    )
