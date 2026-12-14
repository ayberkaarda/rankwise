"""One search, from the query text to explained results."""

import asyncio
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractAsyncContextManager, contextmanager
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any

from psycopg.errors import QueryCanceled
from sqlalchemy import (
    ARRAY,
    JSON,
    ColumnElement,
    Integer,
    Text,
    case,
    cast,
    func,
    literal,
    select,
)
from sqlalchemy.dialects.postgresql import TSQUERY, aggregate_order_by
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from rankwise import telemetry
from rankwise.db.models import Chunk, Source
from rankwise.embedding import Embedder, FloatArray
from rankwise.search.candidates import CandidateList, keyword_candidates, vector_candidates
from rankwise.search.connection import search_connection
from rankwise.search.fusion import FusedHit, rrf_fuse, weighted_fuse
from rankwise.search.highlight import find_spans, words_statement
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
from rankwise.search.query import KeywordQuery, parse_query, validate_query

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

# One inference already uses several cores. Unlike a semaphore, the pool also counts an inference
# whose search was cancelled, because a running one cannot be stopped.
_INFERENCE = ThreadPoolExecutor(max_workers=2, thread_name_prefix="embed-query")


class EmbedderUnavailableError(Exception):
    """The search mode needs the embedding model, which did not load."""


class SearchTimeoutError(Exception):
    """The search took longer than its time budget."""


_OUTCOMES: dict[type[BaseException], str] = {
    EmbedderUnavailableError: "unavailable",
    SearchTimeoutError: "timeout",
}


class _ChangedError(Exception):
    """An ingestion replaced a chunk while the search was using it."""


async def search(
    engine: AsyncEngine,
    embedder: Embedder | None,
    query: str,
    config: SearchConfig,
    *,
    limit: int = 10,
    timeout_seconds: float = 10,
) -> SearchResponse:
    """Return up to `limit` results, best first.

    Raises ValueError for a query or limit that cannot be searched with, and SearchTimeoutError.
    """
    query = validate_query(query)
    if limit < 1:
        raise ValueError("limit must be at least 1")
    with telemetry.observe_search(config.mode, _fusion_of(config), _OUTCOMES):
        if embedder is None and config.mode is not SearchMode.KEYWORD:
            raise EmbedderUnavailableError
        run = _Search(engine, embedder, query, config, limit, timeout_seconds)
        try:
            # The statement timeout alone would not cover the sum of all statements, nor waiting
            # for a connection or the model.
            async with asyncio.timeout(timeout_seconds) as deadline:
                with run.timed("total"):
                    results = await run.results()
        except TimeoutError as error:
            if not deadline.expired():
                raise
            raise SearchTimeoutError from error
        except (DBAPIError, ExceptionGroup) as error:
            if not _is_statement_timeout(error):
                raise
            raise SearchTimeoutError from error
    hybrid = config.mode is SearchMode.HYBRID
    return SearchResponse(
        query=query,
        mode=config.mode,
        fusion=_fusion_of(config),
        k=limit,
        alpha=config.alpha if hybrid else None,
        rrf_k=config.rrf_k,
        candidates=config.candidates,
        timings_ms=run.timings,
        results=results,
    )


def _fusion_of(config: SearchConfig) -> FusionMethod | None:
    return config.fusion if config.mode is SearchMode.HYBRID else None


def _is_statement_timeout(error: Exception) -> bool:
    if isinstance(error, ExceptionGroup):
        return any(_is_statement_timeout(inner) for inner in error.exceptions)
    return isinstance(error, DBAPIError) and isinstance(error.orig, QueryCanceled)


@dataclass(slots=True)
class _Search:
    engine: AsyncEngine
    embedder: Embedder | None
    query: str
    config: SearchConfig
    limit: int
    timeout_seconds: float
    timings: Timings = field(default_factory=Timings)

    @contextmanager
    def timed(self, stage: str) -> Iterator[None]:
        start = perf_counter()
        yield
        setattr(self.timings, stage, (perf_counter() - start) * 1000)

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        """A part of the search, with a span and a measurement around its timing."""
        fusion = _fusion_of(self.config)
        with telemetry.observe_search_stage(name, self.config.mode, fusion), self.timed(name):
            yield

    async def results(self) -> list[SearchResult]:
        """Search on two connections, and again on one if an ingestion interfered.

        The two sides and the explanation see different snapshots of the database. An ingestion
        replaces chunks with new rows, so a chunk that changed shows up as two row ids for one key
        or as a row that is gone. If one side found nothing, the rows may not show it, so the
        sources are compared too. One transaction with one snapshot is immune to all that, but runs
        the sides one after the other.
        """
        generation, query, embedding, keyword, vector = await self._retrieve()
        try:
            hits = self._fuse(keyword, vector)
            async with self._connection() as connection:
                results = await self._explain(connection, query, hits) if hits else []
                if await self._generation(connection) != generation:
                    raise _ChangedError
                return results
        except _ChangedError:
            pass
        async with self._connection(one_snapshot=True) as connection:
            keyword = await self._keyword(connection, query)
            vector = await self._vector(connection, query, embedding)
            hits = self._fuse(keyword, vector)
            return await self._explain(connection, query, hits) if hits else []

    def _connection(
        self, *, one_snapshot: bool = False
    ) -> AbstractAsyncContextManager[AsyncConnection]:
        return search_connection(
            self.engine, self.config, self.timeout_seconds, one_snapshot=one_snapshot
        )

    async def _generation(self, connection: AsyncConnection) -> str | None:
        """Identify the stored chunks of all sources that are searched.

        Replacing the chunks of a source sets its `ingested_at` in the same transaction. A single
        mode needs no comparison, because all its candidates come from one statement.
        """
        if self.config.mode is not SearchMode.HYBRID:
            return None
        times = func.string_agg(
            cast(Source.ingested_at, Text), aggregate_order_by(literal(","), Source.id)
        )
        statement = select(func.md5(times))
        if self.config.source_id is not None:
            statement = statement.where(Source.id == self.config.source_id)
        generation: str | None = await connection.scalar(statement)
        return generation

    async def _retrieve(
        self,
    ) -> tuple[str | None, KeywordQuery, FloatArray | None, CandidateList, CandidateList]:
        """Run the sides that the mode needs, at the same time and each on its own connection.

        No task waits for a connection while it holds one, so a small pool cannot deadlock.
        """
        parsed: asyncio.Future[KeywordQuery] = asyncio.get_running_loop().create_future()

        async def run_keyword() -> tuple[str | None, CandidateList]:
            async with self._connection() as connection:
                # Before either side reads a chunk: the vector side waits for the parsed query.
                generation = await self._generation(connection)
                # The vector side needs the requirements of the query too.
                query = await parse_query(connection, self.query)
                parsed.set_result(query)
                return generation, await self._keyword(connection, query)

        async def run_vector() -> tuple[FloatArray | None, CandidateList]:
            embedding = await self._embed()
            if embedding is None:
                return None, _NO_CANDIDATES
            query = await parsed
            async with self._connection() as connection:
                return embedding, await self._vector(connection, query, embedding)

        async with asyncio.TaskGroup() as tasks:
            keyword = tasks.create_task(run_keyword())
            vector = tasks.create_task(run_vector())
        generation, keywords = keyword.result()
        return generation, parsed.result(), vector.result()[0], keywords, vector.result()[1]

    async def _embed(self) -> FloatArray | None:
        if self.embedder is None or self.config.mode is SearchMode.KEYWORD:
            return None
        with self.stage("embed"):
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(_INFERENCE, self.embedder.embed_query, self.query)

    async def _keyword(self, connection: AsyncConnection, query: KeywordQuery) -> CandidateList:
        if self.config.mode is SearchMode.VECTOR or query.match is None or query.rank is None:
            return _NO_CANDIDATES
        with self.stage("keyword"):
            return await keyword_candidates(connection, query.match, query.rank, self.config)

    async def _vector(
        self, connection: AsyncConnection, query: KeywordQuery, embedding: FloatArray | None
    ) -> CandidateList:
        if embedding is None:
            return _NO_CANDIDATES
        with self.stage("vector"):
            return await vector_candidates(connection, embedding, query.required, self.config)

    def _fuse(self, keyword: CandidateList, vector: CandidateList) -> list[tuple[int, FusedHit]]:
        """Return the best hits with their chunk ids."""
        shared = keyword.chunk_ids.keys() & vector.chunk_ids.keys()
        if any(keyword.chunk_ids[key] != vector.chunk_ids[key] for key in shared):
            raise _ChangedError
        chunk_ids = keyword.chunk_ids | vector.chunk_ids
        sides = (keyword.candidates, vector.candidates)
        if self.config.mode is not SearchMode.HYBRID:
            # The other side is empty, so this keeps the order and the ranks of the only one.
            hits = rrf_fuse(*sides, limit=self.limit)
        else:
            with self.stage("fuse"):
                if self.config.fusion is FusionMethod.RRF:
                    hits = rrf_fuse(*sides, k=self.config.rrf_k, limit=self.limit)
                else:
                    hits = weighted_fuse(*sides, alpha=self.config.alpha, limit=self.limit)
        return [(chunk_ids[hit.key], hit) for hit in hits]

    async def _explain(
        self, connection: AsyncConnection, query: KeywordQuery, hits: list[tuple[int, FusedHit]]
    ) -> list[SearchResult]:
        """Load the chunks of the hits and say why each one is there."""
        with self.stage("explain"):
            rows = await connection.execute(
                select(*_RESULT_COLUMNS, *_matches(query))
                .join(Source, Source.id == Chunk.source_id)
                .where(Chunk.id.in_([chunk_id for chunk_id, _ in hits]))
            )
            chunks = {row.id: row for row in rows}
            if len(chunks) < len(hits):
                raise _ChangedError
            hybrid = self.config.mode is SearchMode.HYBRID
            return [_result(chunks[chunk_id], hit, query, hybrid) for chunk_id, hit in hits]


def _matches(query: KeywordQuery) -> tuple[ColumnElement[Any], ColumnElement[Any]]:
    """Select the numbers, from 1, of the terms in the chunk, and the words that they match."""
    tsqueries = cast([term.tsquery for term in query.terms], ARRAY(Text))
    term = (
        func.unnest(tsqueries)
        .table_valued("tsquery", with_ordinality="number", name="term")
        .render_derived()
    )
    numbers = func.array(
        select(term.c.number)
        .where(Chunk.tsv.bool_op("@@")(cast(term.c.tsquery, TSQUERY)))
        .order_by(term.c.number)
        .correlate(Chunk)
        .scalar_subquery(),
        type_=ARRAY(Integer),
    )
    lexemes = list(dict.fromkeys(lexeme for term in query.terms for _, lexeme in term.lexemes))
    word = words_statement(Chunk.text, lexemes).correlate(Chunk).subquery("match")
    words = select(func.json_agg(func.json_build_array(*word.c), type_=JSON)).scalar_subquery()
    # Reading the words is the expensive part, and pointless for a chunk without any term.
    matches = Chunk.tsv.bool_op("@@")(cast(query.rank, TSQUERY))
    return numbers.label("matched"), case((matches, words)).label("words")


def _result(row: Any, hit: FusedHit, query: KeywordQuery, hybrid: bool) -> SearchResult:
    terms = [query.terms[number - 1] for number in row.matched]
    keyword, vector = hit.keyword, hit.vector
    score = hit.score
    if not hybrid:
        (side,) = filter(None, (keyword, vector))
        score = side.score
    return SearchResult(
        rank=hit.rank,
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
                rank=keyword.rank,
                score=keyword.score,
                contribution=keyword.contribution if hybrid else None,
            )
            if keyword
            else None,
            vector=VectorExplanation(
                rank=vector.rank,
                similarity=vector.score,
                contribution=vector.contribution if hybrid else None,
            )
            if vector
            else None,
            fused_score=hit.score if hybrid else None,
            matched_terms=[term.text for term in terms],
            matched_spans=find_spans(row.text, row.words or [], terms),
        ),
    )
