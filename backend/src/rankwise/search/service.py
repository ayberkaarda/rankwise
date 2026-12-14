"""One search, from the query text to explained results."""

import asyncio
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, nullcontext
from time import perf_counter

from sqlalchemy import ARRAY, ColumnElement, Integer, Text, cast, func, select
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.ext.asyncio import AsyncEngine

from rankwise.db.models import Chunk, Source
from rankwise.embedding import Embedder
from rankwise.search.candidates import CandidateList, keyword_candidates, vector_candidates
from rankwise.search.fusion import FusedHit, rrf_fuse, weighted_fuse
from rankwise.search.highlight import fetch_tokens, find_spans
from rankwise.search.models import (
    Explanation,
    FusionMethod,
    KeywordExplanation,
    SearchConfig,
    SearchMode,
    SearchResponse,
    SearchResult,
    Timings,
    VectorExplanation,
)
from rankwise.search.query import KeywordQuery, Term, parse_query, validate_query

_RESULT_COLUMNS = (
    Chunk.id,
    Chunk.chunk_key,
    Chunk.source_id,
    Source.name.label("source_name"),
    Chunk.path,
    Chunk.lang,
    Chunk.symbol,
    Chunk.kind,
    Chunk.start_line,
    Chunk.end_line,
    Chunk.text,
    Chunk.context_header,
)
_NO_CANDIDATES = CandidateList([], {})


class EmbedderUnavailableError(Exception):
    """The search mode needs the embedding model, which did not load."""


async def search(
    engine: AsyncEngine,
    embedder: Embedder | None,
    query: str,
    config: SearchConfig,
    *,
    limit: int = 10,
) -> SearchResponse:
    """Return up to `limit` results, best first.

    Raises ValueError for a query or limit that cannot be searched with.
    """
    query = validate_query(query)
    if limit < 1:
        raise ValueError("limit must be at least 1")
    if embedder is None and config.mode is not SearchMode.KEYWORD:
        raise EmbedderUnavailableError
    hybrid = config.mode is SearchMode.HYBRID
    timings = Timings()
    with _timed(timings, "total"):
        keyword_query, keyword, vector = await _retrieve(engine, embedder, query, config, timings)
        hits = _fuse(keyword, vector, config, limit, timings)
        chunk_ids = keyword.chunk_ids | vector.chunk_ids
        results = await _explain(engine, hits, chunk_ids, keyword_query, hybrid)
    return SearchResponse(
        query=query,
        mode=config.mode,
        fusion=config.fusion if hybrid else None,
        k=limit,
        alpha=config.alpha if hybrid else None,
        rrf_k=config.rrf_k,
        candidates=config.candidates,
        timings_ms=timings,
        results=results,
    )


@contextmanager
def _timed(timings: Timings, stage: str) -> Iterator[None]:
    start = perf_counter()
    yield
    setattr(timings, stage, (perf_counter() - start) * 1000)


async def _retrieve(
    engine: AsyncEngine,
    embedder: Embedder | None,
    query: str,
    config: SearchConfig,
    timings: Timings,
) -> tuple[KeywordQuery, CandidateList, CandidateList]:
    """Run the sides that the mode needs, at the same time and each on its own connection.

    No task waits for a connection while it holds one, so a small pool cannot deadlock.
    """
    parsed: asyncio.Future[KeywordQuery] = asyncio.get_running_loop().create_future()

    async def run_keyword() -> CandidateList:
        searched = config.mode is not SearchMode.VECTOR
        with _timed(timings, "keyword") if searched else nullcontext():
            async with engine.connect() as connection:
                # The vector side needs the exclusions too.
                keyword_query = await parse_query(connection, query)
                parsed.set_result(keyword_query)
                if not searched:
                    return _NO_CANDIDATES
                return await keyword_candidates(connection, keyword_query, config)

    async def run_vector() -> CandidateList:
        if embedder is None or config.mode is SearchMode.KEYWORD:
            return _NO_CANDIDATES
        with _timed(timings, "embed"):
            embedding = await asyncio.to_thread(embedder.embed_query, query)
        keyword_query = await parsed
        with _timed(timings, "vector"):
            async with engine.connect() as connection:
                return await vector_candidates(connection, embedding, keyword_query, config)

    async with asyncio.TaskGroup() as tasks:
        keyword = tasks.create_task(run_keyword())
        vector = tasks.create_task(run_vector())
    return parsed.result(), keyword.result(), vector.result()


def _fuse(
    keyword: CandidateList,
    vector: CandidateList,
    config: SearchConfig,
    limit: int,
    timings: Timings,
) -> list[FusedHit]:
    sides = (keyword.candidates, vector.candidates)
    if config.mode is not SearchMode.HYBRID:
        # The other side is empty, so this keeps the order and the ranks of the only one.
        return rrf_fuse(*sides, limit=limit)
    with _timed(timings, "fuse"):
        if config.fusion is FusionMethod.RRF:
            return rrf_fuse(*sides, k=config.rrf_k, limit=limit)
        return weighted_fuse(*sides, alpha=config.alpha, limit=limit)


async def _explain(
    engine: AsyncEngine,
    hits: list[FusedHit],
    chunk_ids: dict[str, int],
    query: KeywordQuery,
    hybrid: bool,
) -> list[SearchResult]:
    """Load the chunks of the hits and say why each one is there.

    A chunk that a re-ingestion removed after it was ranked is left out.
    """
    if not hits:
        return []
    async with engine.connect() as connection:
        ids = [chunk_ids[hit.key] for hit in hits]
        rows = await connection.execute(
            select(*_RESULT_COLUMNS, _matched_terms(query.terms).label("matched"))
            .join(Source, Source.id == Chunk.source_id)
            .where(Chunk.id.in_(ids))
        )
        chunks = {row.id: row for row in rows}
        tokens = await fetch_tokens(connection, [row.id for row in chunks.values() if row.matched])

    results: list[SearchResult] = []
    for hit in hits:
        row = chunks.get(chunk_ids[hit.key])
        if row is None:
            continue
        terms = [query.terms[number - 1] for number in row.matched]
        score = hit.score
        if not hybrid:
            (side,) = filter(None, (hit.keyword, hit.vector))
            score = side.score
        results.append(
            SearchResult(
                rank=len(results) + 1,
                chunk_key=row.chunk_key,
                source_id=row.source_id,
                source_name=row.source_name,
                path=row.path,
                lang=row.lang,
                symbol=row.symbol,
                kind=row.kind,
                start_line=row.start_line,
                end_line=row.end_line,
                text=row.text,
                context_header=row.context_header,
                score=score,
                explain=Explanation(
                    keyword=KeywordExplanation(
                        rank=hit.keyword.rank,
                        score=hit.keyword.score,
                        contribution=hit.keyword.contribution if hybrid else None,
                    )
                    if hit.keyword
                    else None,
                    vector=VectorExplanation(
                        rank=hit.vector.rank,
                        similarity=hit.vector.score,
                        contribution=hit.vector.contribution if hybrid else None,
                    )
                    if hit.vector
                    else None,
                    fused_score=hit.score if hybrid else None,
                    matched_terms=[term.text for term in terms],
                    matched_spans=find_spans(row.text, tokens.get(row.id, ()), terms),
                ),
            )
        )
    return results


def _matched_terms(terms: Sequence[Term]) -> ColumnElement[Sequence[int]]:
    """Select the numbers, from 1, of the terms that occur in the chunk."""
    tsqueries = cast([term.tsquery for term in terms], ARRAY(Text))
    term = (
        func.unnest(tsqueries)
        .table_valued("tsquery", with_ordinality="number", name="term")
        .render_derived()
    )
    return func.array(
        select(term.c.number)
        .where(Chunk.tsv.bool_op("@@")(cast(term.c.tsquery, TSQUERY)))
        .order_by(term.c.number)
        .correlate(Chunk)
        .scalar_subquery(),
        type_=ARRAY(Integer),
    )
