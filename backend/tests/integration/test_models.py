from collections.abc import AsyncIterator

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from rankwise.db.models import (
    Chunk,
    ChunkKind,
    EvalQuery,
    EvalSet,
    Experiment,
    ExperimentQueryResult,
    ExperimentResult,
    Metric,
    Source,
    SourceKind,
    SourceStatus,
)
from rankwise.db.session import create_engine, create_session_factory
from tests.support.hash_embedder import HashEmbedder


@pytest.fixture
async def session(database_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_engine(database_url)
    async with create_session_factory(engine)() as session:
        yield session
    await engine.dispose()


def _chunk(source: Source, key: str, text: str, header: str = "") -> Chunk:
    return Chunk(
        source_id=source.id,
        chunk_strategy="ast",
        chunk_key=key,
        path="retry.py",
        kind=ChunkKind.FUNCTION,
        start_line=1,
        end_line=3,
        text=text,
        context_header=header,
        embedding=HashEmbedder().embed_documents([text])[0],
    )


async def _add_source(session: AsyncSession) -> Source:
    source = Source(kind=SourceKind.REPO, uri="https://example.com/repo.git", name="repo")
    session.add(source)
    await session.flush()
    return source


async def _add_experiment(session: AsyncSession) -> tuple[Experiment, EvalQuery]:
    eval_set = EvalSet(name="demo")
    session.add(eval_set)
    await session.flush()
    query = EvalQuery(
        eval_set_id=eval_set.id,
        position=1,
        query="retry with backoff",
        category="concept",
        relevant_chunk_keys=["retry.py#retry"],
    )
    experiment = Experiment(name="modes", eval_set_id=eval_set.id, config={"variants": []})
    session.add_all([query, experiment])
    await session.flush()
    return experiment, query


async def test_new_source_is_queued(session: AsyncSession) -> None:
    source = await _add_source(session)
    await session.refresh(source)

    assert source.status is SourceStatus.QUEUED
    assert source.stage is None
    assert (source.processed, source.total) == (0, 0)


async def test_context_header_outweighs_text_in_keyword_rank(session: AsyncSession) -> None:
    source = await _add_source(session)
    session.add_all(
        [
            _chunk(source, "in-text", "backoff", header="other"),
            _chunk(source, "in-header", "other", header="backoff"),
        ]
    )
    await session.flush()

    query = func.websearch_to_tsquery("english", "backoff")
    ranked = await session.scalars(
        select(Chunk.chunk_key)
        .where(Chunk.tsv.bool_op("@@")(query))
        .order_by(func.ts_rank_cd(Chunk.tsv, query).desc())
    )

    assert ranked.all() == ["in-header", "in-text"]


async def test_nearest_chunk_by_cosine_distance(session: AsyncSession) -> None:
    source = await _add_source(session)
    session.add_all(
        [
            _chunk(source, "retry", "retry request with backoff"),
            _chunk(source, "parse", "parse yaml file"),
        ]
    )
    await session.flush()

    vector = HashEmbedder().embed_query("backoff request")
    nearest = await session.scalar(
        select(Chunk.chunk_key).order_by(Chunk.embedding.cosine_distance(vector)).limit(1)
    )

    assert nearest == "retry"


async def test_chunk_key_is_unique_per_source_and_strategy(session: AsyncSession) -> None:
    source = await _add_source(session)
    session.add_all([_chunk(source, "same", "a"), _chunk(source, "same", "b")])

    with pytest.raises(IntegrityError, match="uq_chunk_source_id_chunk_strategy_chunk_key"):
        await session.flush()


async def test_eval_query_needs_a_relevant_key(session: AsyncSession) -> None:
    _, query = await _add_experiment(session)
    query.relevant_chunk_keys = []

    with pytest.raises(IntegrityError, match="ck_eval_query_has_relevant_keys"):
        await session.flush()


async def test_aggregate_results_are_unique_even_without_a_cutoff(session: AsyncSession) -> None:
    experiment, _ = await _add_experiment(session)
    session.add_all(
        ExperimentResult(
            experiment_id=experiment.id,
            variant_label="hybrid",
            metric=Metric.LATENCY_P50_MS,
            value=value,
        )
        for value in (1.0, 2.0)
    )

    with pytest.raises(IntegrityError, match="uq_experiment_result"):
        await session.flush()


async def test_ranking_metric_needs_a_cutoff(session: AsyncSession) -> None:
    experiment, _ = await _add_experiment(session)
    session.add(
        ExperimentResult(
            experiment_id=experiment.id, variant_label="hybrid", metric=Metric.NDCG, value=0.5
        )
    )

    with pytest.raises(IntegrityError, match="ck_experiment_result_cutoff"):
        await session.flush()


async def test_per_query_result_allows_no_relevant_hit(session: AsyncSession) -> None:
    experiment, query = await _add_experiment(session)
    result = ExperimentQueryResult(
        experiment_id=experiment.id,
        variant_label="keyword",
        eval_query_id=query.id,
        recall_at_5=0.0,
        recall_at_10=0.0,
        mrr_at_10=0.0,
        ndcg_at_10=0.0,
        latency_ms=1.5,
    )
    session.add(result)
    await session.flush()
    await session.refresh(result)

    assert result.first_relevant_rank is None
