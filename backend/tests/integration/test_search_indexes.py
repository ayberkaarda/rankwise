"""Plans and filtered vector search on enough rows for the planner to want the indexes."""

import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import numpy as np
import pytest
from sqlalchemy import ClauseElement, Executable, Select, insert, text
from sqlalchemy import create_engine as create_sync_engine
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.schema import CreateIndex
from sqlalchemy.sql.compiler import SQLCompiler

from rankwise.db.models import Chunk, Source
from rankwise.db.session import create_engine
from rankwise.embedding import FloatArray
from rankwise.search.candidates import keyword_statement, vector_candidates, vector_statement
from rankwise.search.models import SearchConfig
from rankwise.search.query import KeywordQuery
from tests.integration.conftest import temporary_database

LARGE = uuid.UUID(int=1)
SMALL = uuid.UUID(int=2)
SMALL_CHUNKS = 60
NOTHING_EXCLUDED = KeywordQuery(match=None, rank=None, allowed=None, terms=())

# One chunk in 200 belongs to the small source, and one in 100 contains the word "backoff".
# The "n * 0" makes PostgreSQL draw new random values for every row.
_CHUNKS = """
INSERT INTO chunk (source_id, chunk_strategy, chunk_key, path, kind, start_line, end_line, text,
                   embedding)
SELECT CASE WHEN n % 200 = 0 THEN CAST(:small AS uuid) ELSE :large END,
       'default', 'key' || n, 'path', 'function', 1, 1,
       (SELECT string_agg('w' || (random() * 5000)::int, ' ') FROM generate_series(1, 60 + n * 0))
       || CASE WHEN n % 100 = 7 THEN ' backoff' ELSE '' END,
       (SELECT array_agg(random() - 0.5) FROM generate_series(1, 384 + n * 0))::vector
FROM generate_series(1, :count) n
"""


@pytest.fixture(scope="module")
def filled_database_url(server_url: str, migrated_template: str) -> Iterator[str]:
    with temporary_database(server_url, template=migrated_template) as url:
        engine = create_sync_engine(url, isolation_level="AUTOCOMMIT")
        (hnsw,) = (index for index in Chunk.__table__.indexes if index.name == "ix_chunk_embedding")  # type: ignore[attr-defined]
        parameters = {"large": LARGE, "small": SMALL}
        with engine.connect() as connection:
            connection.execute(text("SELECT setseed(0.5)"))
            for source_id, name in ((LARGE, "large"), (SMALL, "small")):
                values = {"id": source_id, "kind": "repo", "uri": name, "name": name}
                connection.execute(insert(Source).values(**values, status="ready"))
            # Building the index once is much faster than maintaining it row by row.
            connection.execute(text("DROP INDEX ix_chunk_embedding"))
            connection.execute(text(_CHUNKS), {**parameters, "count": SMALL_CHUNKS * 200})
            connection.execute(CreateIndex(hnsw))
            connection.execute(text("VACUUM ANALYZE"))
        engine.dispose()
        yield url


@pytest.fixture
async def engine(filled_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(filled_database_url)
    yield engine
    await engine.dispose()


@pytest.fixture(scope="module")
def embedding() -> FloatArray:
    vector = np.random.default_rng(7).standard_normal(384).astype(np.float32)
    normalised: FloatArray = vector / np.linalg.norm(vector)
    return normalised


class Explain(Executable, ClauseElement):
    inherit_cache = False

    def __init__(self, statement: Select[int, str, uuid.UUID, str, float]) -> None:
        self.statement = statement


@compiles(Explain)
def _compile_explain(element: Explain, compiler: SQLCompiler, **options: Any) -> str:
    return f"EXPLAIN {compiler.process(element.statement, **options)}"


async def _explain(
    connection: AsyncConnection, statement: Select[int, str, uuid.UUID, str, float]
) -> str:
    return "\n".join(await connection.scalars(Explain(statement)))


async def test_keyword_search_uses_the_gin_index(engine: AsyncEngine) -> None:
    statement = keyword_statement("'backoff' | 'retri'", "'backoff' | 'retri'", SearchConfig())

    async with engine.connect() as connection:
        plan = await _explain(connection, statement)

    assert "Bitmap Index Scan on ix_chunk_tsv" in plan, plan


@pytest.mark.parametrize("allowed", [None, "!'backoff'"])
async def test_vector_search_uses_the_hnsw_index(
    engine: AsyncEngine, embedding: FloatArray, allowed: str | None
) -> None:
    async with engine.connect() as connection:
        plan = await _explain(connection, vector_statement(embedding, allowed, SearchConfig()))

    assert "Index Scan using ix_chunk_embedding" in plan, plan


@pytest.mark.parametrize("max_scan_tuples", [20_000, 200])
async def test_selective_source_filter_still_fills_the_candidate_list(
    engine: AsyncEngine, embedding: FloatArray, max_scan_tuples: int
) -> None:
    config = SearchConfig(source_id=SMALL)
    statement = vector_statement(embedding, None, config)
    async with engine.connect() as connection:
        # The planner would rather read the small source through its own index, which needs no help.
        # Estimates can be wrong, so force the HNSW index.
        await connection.execute(text("SET LOCAL enable_sort = off"))
        await connection.execute(text(f"SET LOCAL hnsw.max_scan_tuples = {max_scan_tuples}"))
        assert "ix_chunk_embedding" in await _explain(connection, statement)
        await connection.execute(text("SET LOCAL hnsw.iterative_scan = off"))
        naive = (await connection.execute(statement)).all()

        found = await vector_candidates(connection, embedding, NOTHING_EXCLUDED, config)

        exact = await connection.execute(vector_statement(embedding, None, config, exact=True))
        expected = [row.id for row in exact][: config.candidates]

    assert len(naive) < 10
    assert [found.chunk_ids[candidate.key] for candidate in found.candidates] == expected


async def test_index_scan_finds_the_nearest_chunks(
    engine: AsyncEngine, embedding: FloatArray
) -> None:
    config = SearchConfig(ef_search=400)
    async with engine.connect() as connection:
        found = await vector_candidates(connection, embedding, NOTHING_EXCLUDED, config)
        exact = await connection.execute(vector_statement(embedding, None, config, exact=True))
        expected = {row.id for row in exact.all()[: config.candidates]}

    assert len(found.candidates) == config.candidates
    assert len(expected & set(found.chunk_ids.values())) >= 0.7 * config.candidates
