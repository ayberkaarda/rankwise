import uuid
from collections.abc import AsyncIterator
from contextlib import nullcontext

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
    ExperimentComparison,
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


async def _add_experiment(
    session: AsyncSession, set_name: str = "demo"
) -> tuple[Experiment, EvalQuery]:
    source = Source(kind=SourceKind.REPO, uri=f"https://example.com/{set_name}", name=set_name)
    session.add(source)
    await session.flush()
    eval_set = EvalSet(name=set_name, source_id=source.id, sha256="0")
    session.add(eval_set)
    await session.flush()
    query = EvalQuery(
        eval_set_id=eval_set.id,
        position=1,
        key="retry",
        query="retry with backoff",
        category="concept",
        relevant_chunk_keys=["retry.py#retry"],
    )
    experiment = Experiment(name="modes", eval_set_id=eval_set.id, config={"variants": []})
    session.add_all([query, experiment])
    await session.flush()
    return experiment, query


def _query_result(
    experiment: Experiment, query: EvalQuery, eval_set_id: uuid.UUID
) -> ExperimentQueryResult:
    return ExperimentQueryResult(
        experiment_id=experiment.id,
        variant_label="keyword",
        eval_query_id=query.id,
        eval_set_id=eval_set_id,
        recall_at_5=0.0,
        recall_at_10=0.0,
        mrr_at_10=0.0,
        ndcg_at_10=0.0,
        latencies_ms=[1.5],
    )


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


@pytest.mark.parametrize(
    "keys", [[], [None], ["retry.py#retry", None], [""], ["retry.py#retry", " \t"]]
)
async def test_eval_query_needs_usable_relevant_keys(
    session: AsyncSession, keys: list[str]
) -> None:
    _, query = await _add_experiment(session)
    query.relevant_chunk_keys = keys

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
    result = _query_result(experiment, query, eval_set_id=query.eval_set_id)
    session.add(result)
    await session.flush()
    await session.refresh(result)

    assert result.first_relevant_rank is None


@pytest.mark.parametrize("claimed_set", ["experiment", "query"])
async def test_per_query_result_rejects_a_query_of_another_set(
    session: AsyncSession, claimed_set: str
) -> None:
    experiment, _ = await _add_experiment(session, "first")
    _, foreign_query = await _add_experiment(session, "second")
    owner = experiment if claimed_set == "experiment" else foreign_query
    session.add(_query_result(experiment, foreign_query, eval_set_id=owner.eval_set_id))

    with pytest.raises(IntegrityError, match="fk_experiment_query_result"):
        await session.flush()


@pytest.mark.parametrize("latencies", [[], [1.0, -0.1], [1.0, None]])
async def test_per_query_result_needs_usable_latencies(
    session: AsyncSession, latencies: list[float]
) -> None:
    experiment, query = await _add_experiment(session)
    result = _query_result(experiment, query, eval_set_id=query.eval_set_id)
    result.latencies_ms = latencies
    session.add(result)

    with pytest.raises(IntegrityError, match="ck_experiment_query_result_latencies"):
        await session.flush()


async def test_only_one_version_of_an_eval_set_is_current(session: AsyncSession) -> None:
    source = await _add_source(session)
    old, current, another = (
        EvalSet(name="demo", source_id=source.id, sha256=str(i), superseded=i == 0)
        for i in range(3)
    )
    session.add_all([old, current])
    await session.flush()
    session.add(another)

    with pytest.raises(IntegrityError, match="uq_eval_set_current_name"):
        await session.flush()


@pytest.mark.parametrize(
    ("low", "high", "valid"),
    [(-0.1, 0.1, True), (None, None, True), (0.1, -0.1, False), (None, 0.1, False)],
)
async def test_a_comparison_has_a_whole_interval_or_none(
    session: AsyncSession, low: float | None, high: float | None, valid: bool
) -> None:
    experiment, _ = await _add_experiment(session)
    session.add(
        ExperimentComparison(
            experiment_id=experiment.id,
            variant_label="a",
            baseline_label="b",
            delta=0.0,
            ci_low=low,
            ci_high=high,
        )
    )

    with (
        nullcontext()
        if valid
        else pytest.raises(IntegrityError, match="ck_experiment_comparison_interval")
    ):
        await session.flush()
