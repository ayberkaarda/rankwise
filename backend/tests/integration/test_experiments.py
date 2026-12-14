"""Running experiments: honest numbers, and no mixture of two attempts or two source versions."""

import asyncio
import uuid
import weakref
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest
from sqlalchemy import func, select, update

from rankwise.config import Settings
from rankwise.db.models import (
    Chunk,
    ExperimentComparison,
    ExperimentQueryResult,
    ExperimentResult,
    ExperimentStatus,
    Source,
    SourceStatus,
)
from rankwise.db.session import create_engine
from rankwise.evaluation import runner as runner_module
from rankwise.evaluation.golden import GoldenQuery, GoldenSet
from rankwise.evaluation.provenance import describe_run
from rankwise.evaluation.schedule import variant_order
from rankwise.evaluation.variants import DEFAULT_VARIANTS
from rankwise.ingest.pipeline import Pipeline, fingerprint
from rankwise.ingest.queue import JobQueue, submit_document
from rankwise.ingest.worker import Step, experiment_step, ingestion_step, work
from rankwise.jobs import ClaimLostError
from rankwise.search.models import SearchMode, SearchResponse
from rankwise.search.service import SearchTimeoutError, search
from tests.support.corpus import Passage, add_source
from tests.support.evaluation import GOLDEN, PASSAGES, Lab
from tests.support.hash_embedder import HashEmbedder

SEARCHES_PER_PASS = len(GOLDEN.queries) * len(DEFAULT_VARIANTS)
ALL_SEARCHES = SEARCHES_PER_PASS * (1 + runner_module.TIMING_PASSES)

type Hook = Callable[[], Awaitable[None]]


@pytest.fixture
async def lab(database_url: str) -> AsyncIterator[Lab]:
    engine = create_engine(database_url)
    yield await Lab.create(Settings(database_url=database_url), engine)
    await engine.dispose()


@pytest.fixture
def before_search(monkeypatch: pytest.MonkeyPatch) -> dict[int, Hook]:
    """Functions to call before the n-th search, counted from 1 over all runs."""
    hooks: dict[int, Hook] = {}
    count = 0

    async def hooked(*args: Any, **kwargs: Any) -> SearchResponse:
        nonlocal count
        count += 1
        if count in hooks:
            await hooks[count]()
        return await search(*args, **kwargs)

    monkeypatch.setattr(runner_module, "search", hooked)
    return hooks


async def _measurements(lab: Lab, experiment_id: uuid.UUID) -> list[tuple[Any, ...]]:
    """Everything that a run stored, except latencies."""
    result = ExperimentResult
    comparison = ExperimentComparison
    score = ExperimentQueryResult
    statements = (
        select(result.variant_label, result.metric, result.k, result.value)
        .where(result.experiment_id == experiment_id, result.k.is_not(None))
        .order_by(result.variant_label, result.metric, result.k),
        select(
            comparison.variant_label,
            comparison.baseline_label,
            comparison.delta,
            comparison.ci_low,
            comparison.ci_high,
        )
        .where(comparison.experiment_id == experiment_id)
        .order_by(comparison.variant_label),
        select(
            score.variant_label,
            score.eval_query_id,
            score.recall_at_5,
            score.recall_at_10,
            score.mrr_at_10,
            score.ndcg_at_10,
            score.first_relevant_rank,
        )
        .where(score.experiment_id == experiment_id)
        .order_by(score.variant_label, score.eval_query_id),
    )
    async with lab.sessions() as session:
        stored = [
            tuple(row) for statement in statements for row in await session.execute(statement)
        ]
    assert stored
    return stored


async def test_the_same_experiment_twice_gives_identical_numbers(lab: Lab) -> None:
    first, second = await lab.submit(), await lab.submit()

    assert await lab.work()
    assert await lab.work()

    assert (await lab.experiment(first)).status is ExperimentStatus.DONE
    assert await _measurements(lab, first) == await _measurements(lab, second)


async def test_every_query_is_scored_once_and_timed_in_every_pass(lab: Lab) -> None:
    experiment_id = await lab.submit()
    await lab.work()

    async with lab.sessions() as session:
        scores = (
            await session.scalars(
                select(ExperimentQueryResult).where(
                    ExperimentQueryResult.experiment_id == experiment_id
                )
            )
        ).all()
        keyword_recall = await session.scalar(
            select(ExperimentResult.value).where(
                ExperimentResult.variant_label == "Keyword",
                ExperimentResult.metric == "recall",
                ExperimentResult.k == 10,
            )
        )
    assert len(scores) == SEARCHES_PER_PASS
    assert all(len(score.latencies_ms) == runner_module.TIMING_PASSES for score in scores)
    assert all(latency > 0 for score in scores for latency in score.latencies_ms)
    # Three queries are literal words of their answers. The fourth shares none.
    assert keyword_recall == 0.75


async def test_a_run_records_what_it_depends_on(lab: Lab) -> None:
    experiment_id = await lab.submit()
    await lab.work()

    experiment = await lab.experiment(experiment_id)
    assert (experiment.progress_done, experiment.progress_total) == (ALL_SEARCHES, ALL_SEARCHES)
    assert experiment.source_fingerprint == fingerprint("v1", lab.settings)
    provenance = experiment.provenance
    assert provenance is not None
    assert provenance["source"]["fingerprint"] == experiment.source_fingerprint
    assert provenance["source"]["chunk_count"] == len(PASSAGES)
    assert provenance["chunking"]["max_chars"] == lab.settings.chunk_max_chars
    assert provenance["procedure"] == {"results": 10, "quality_passes": 1, "timing_passes": 5}
    assert provenance["machine"]["cpu"]


async def test_every_timing_pass_follows_the_balanced_schedule(
    lab: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[str, SearchMode, float]] = []

    async def recording(*args: Any, **kwargs: Any) -> SearchResponse:
        seen.append((args[2], args[3].mode, args[3].alpha))
        return await search(*args, **kwargs)

    monkeypatch.setattr(runner_module, "search", recording)
    await lab.submit()
    await lab.work()

    expected = [
        (query.query, DEFAULT_VARIANTS[v].mode, DEFAULT_VARIANTS[v].alpha or 0.5)
        for number in range(1 + runner_module.TIMING_PASSES)
        for index, query in enumerate(GOLDEN.queries)
        for v in variant_order(
            len(DEFAULT_VARIANTS),
            query=index,
            number=number,
            passes=runner_module.TIMING_PASSES,
        )
    ]
    assert seen == expected


async def test_a_run_does_not_keep_what_the_searches_returned(
    lab: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With 1,000 queries and 12 variants, the texts of all results would not fit in memory."""
    returned: list[weakref.ref[SearchResponse]] = []
    most = 0

    async def watched(*args: Any, **kwargs: Any) -> SearchResponse:
        nonlocal most
        most = max(most, sum(reference() is not None for reference in returned))
        response = await search(*args, **kwargs)
        returned.append(weakref.ref(response))
        return response

    monkeypatch.setattr(runner_module, "search", watched)
    experiment_id = await lab.submit()
    await lab.work()

    assert (await lab.experiment(experiment_id)).status is ExperimentStatus.DONE
    assert len(returned) == ALL_SEARCHES
    assert most <= 2


async def test_searches_stay_inside_the_source_of_the_set(database_url: str) -> None:
    engine = create_engine(database_url)
    golden = GoldenSet("one", "x", (GoldenQuery("q", "jitter", "keyword", ("a.py#jitter",)),))
    lab = await Lab.create(Settings(database_url=database_url), engine, golden)
    # Without the filter, these would push the right chunk down.
    await add_source(engine, [Passage(f"a{i}", "jitter " * 5) for i in range(10)], name="other")
    experiment_id = await lab.submit()

    await lab.work()

    async with lab.sessions() as session:
        ranks = await session.scalars(
            select(ExperimentQueryResult.first_relevant_rank).where(
                ExperimentQueryResult.experiment_id == experiment_id
            )
        )
        assert set(ranks) == {1}
    await engine.dispose()


async def test_missing_relevant_keys_are_named_before_anything_runs(
    lab: Lab, before_search: dict[int, Hook]
) -> None:
    async def unexpected() -> None:
        pytest.fail("nothing should have been searched")

    async with lab.sessions.begin() as session:
        await session.execute(
            update(Chunk).where(Chunk.chunk_key == "c.py#parse").values(chunk_key="c.py#renamed")
        )
    before_search[1] = unexpected
    experiment_id = await lab.submit()

    await lab.work()

    experiment = await lab.experiment(experiment_id)
    assert (experiment.status, experiment.error) == (
        ExperimentStatus.FAILED,
        "The source 'repo' has no chunk with these relevant keys: c.py#parse",
    )


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ({"status": SourceStatus.FAILED, "fingerprint": None}, "is not completely ingested"),
        ({"fingerprint": None}, "is not completely ingested"),
        ({"fingerprint": "v1:other-settings"}, "with other settings or another model"),
    ],
)
async def test_a_source_that_cannot_be_measured_fails_the_run(
    lab: Lab, source: dict[str, object], message: str
) -> None:
    await lab.change_source(**source)
    experiment_id = await lab.submit()

    await lab.work()

    experiment = await lab.experiment(experiment_id)
    assert experiment.status is ExperimentStatus.FAILED
    assert message in (experiment.error or "")


@pytest.mark.parametrize("number", [2, SEARCHES_PER_PASS + 1, ALL_SEARCHES])
async def test_new_content_during_a_run_fails_it(
    lab: Lab, before_search: dict[int, Hook], number: int
) -> None:
    async def ingest_other_content() -> None:
        await lab.change_source(fingerprint=fingerprint("v2", lab.settings), queued_at=func.now())

    before_search[number] = ingest_other_content
    experiment_id = await lab.submit()

    await lab.work()

    experiment = await lab.experiment(experiment_id)
    assert (experiment.status, experiment.error) == (
        ExperimentStatus.FAILED,
        "The source 'repo' was ingested with other content while the experiment was running. "
        "Start a new experiment",
    )
    assert await lab.count_results(experiment_id) == 0


async def test_new_content_right_before_the_results_are_stored_fails_the_run(
    lab: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def describe_late(*args: Any) -> dict[str, Any]:
        await lab.change_source(fingerprint=fingerprint("v2", lab.settings))
        return await describe_run(*args)

    monkeypatch.setattr(runner_module, "describe_run", describe_late)
    experiment_id = await lab.submit()

    await lab.work()

    assert (await lab.experiment(experiment_id)).status is ExperimentStatus.FAILED
    assert await lab.count_results(experiment_id) == 0


async def test_content_that_changed_and_changed_back_fails_the_run(
    lab: Lab, before_search: dict[int, Hook]
) -> None:
    async def ingest_twice() -> None:
        await lab.change_source(ingested_at=func.now())

    before_search[2] = ingest_twice
    experiment_id = await lab.submit()

    await lab.work()

    experiment = await lab.experiment(experiment_id)
    assert experiment.status is ExperimentStatus.FAILED
    assert "was ingested with other content" in (experiment.error or "")


@pytest.mark.parametrize(
    "state",
    [
        {"status": SourceStatus.QUEUED, "queued_at": func.now()},
        {"status": SourceStatus.RUNNING},
        {"status": SourceStatus.FAILED, "error": "Could not fetch"},
    ],
)
async def test_an_update_that_changes_no_chunks_does_not_disturb_a_run(
    lab: Lab, before_search: dict[int, Hook], monkeypatch: pytest.MonkeyPatch, state: dict[str, Any]
) -> None:
    monkeypatch.setattr(runner_module, "_REPORT_SECONDS", float("inf"))
    reference = await lab.submit()
    await lab.work()

    async def change_state() -> None:
        await lab.change_source(**state)

    before_search[ALL_SEARCHES + 3] = change_state
    disturbed = await lab.submit()
    await lab.work()

    assert (await lab.experiment(disturbed)).status is ExperimentStatus.DONE
    assert await _measurements(lab, disturbed) == await _measurements(lab, reference)


async def test_the_chunks_that_a_failed_update_left_can_be_measured(lab: Lab) -> None:
    await lab.change_source(status=SourceStatus.FAILED, error="Could not fetch")
    experiment_id = await lab.submit()

    await lab.work()

    assert (await lab.experiment(experiment_id)).status is ExperimentStatus.DONE


async def _upload(lab: Lab) -> uuid.UUID:
    async with lab.sessions.begin() as session:
        return (await submit_document(session, name="a.md", content=b"# A\n\ntext\n")).id


def _steps(lab: Lab) -> tuple[Step, Step]:
    sources = JobQueue(lab.sessions, lease_seconds=60, max_attempts=3)
    return (
        ingestion_step(sources, Pipeline(lab.settings, sources, HashEmbedder())),
        experiment_step(lab.queue, lab.runner()),
    )


async def test_a_run_steps_aside_for_an_ingestion_and_starts_over(
    lab: Lab, before_search: dict[int, Hook], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner_module, "_REPORT_SECONDS", 0)
    reference = await lab.submit()
    await lab.work()

    async def upload() -> None:
        await _upload(lab)

    async def too_late() -> None:
        pytest.fail("the ingestion had to wait")

    # In the last pass, when nearly everything is measured.
    before_search[2 * ALL_SEARCHES - 2] = upload
    before_search[2 * ALL_SEARCHES - 1] = too_late
    experiment_id = await lab.submit()
    ingest, measure = _steps(lab)

    assert await measure()
    experiment = await lab.experiment(experiment_id)
    assert (experiment.status, experiment.progress_done) == (ExperimentStatus.QUEUED, 0)
    assert (experiment.claim_token, await lab.count_results(experiment_id)) == (None, 0)

    before_search.clear()
    assert await ingest()
    assert await measure()
    assert (await lab.experiment(experiment_id)).status is ExperimentStatus.DONE
    assert await _measurements(lab, experiment_id) == await _measurements(lab, reference)


async def test_a_run_does_not_step_aside_for_ever(
    lab: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner_module, "_REPORT_SECONDS", 0)
    experiment_id = await lab.submit()
    # Never ingested, as if another one followed each time.
    await _upload(lab)

    assert [await lab.work() for _ in range(4)] == [True, True, True, False]

    experiment = await lab.experiment(experiment_id)
    assert (experiment.status, experiment.attempts) == (ExperimentStatus.DONE, 3)


async def test_an_experiment_waits_for_its_source(lab: Lab) -> None:
    await lab.change_source(status=SourceStatus.RUNNING)
    await lab.submit()
    assert await lab.queue.claim() is None

    await lab.change_source(status=SourceStatus.READY)
    assert await lab.queue.claim() is not None


async def test_a_worker_that_lost_its_lease_stores_nothing(
    lab: Lab, before_search: dict[int, Hook]
) -> None:
    experiment_id = await lab.submit()

    async def let_another_worker_finish() -> None:
        before_search.clear()
        await lab.expire_lease()
        assert await lab.work()
        assert await lab.count_results(experiment_id) == SEARCHES_PER_PASS

    # Right before its last search, when the first worker has nearly everything.
    before_search[ALL_SEARCHES] = let_another_worker_finish
    assert await lab.work()

    experiment = await lab.experiment(experiment_id)
    assert (experiment.status, experiment.attempts) == (ExperimentStatus.DONE, 2)
    assert await lab.count_results(experiment_id) == SEARCHES_PER_PASS


async def test_a_killed_run_starts_over(lab: Lab) -> None:
    experiment_id = await lab.submit()
    lost = await lab.queue.claim()
    assert lost is not None
    await lab.queue.start(lost)
    await lab.queue.report_progress(lost, 20, ALL_SEARCHES)
    assert await lab.queue.claim() is None
    await lab.expire_lease()

    assert await lab.work()

    experiment = await lab.experiment(experiment_id)
    assert (experiment.status, experiment.attempts) == (ExperimentStatus.DONE, 2)
    with pytest.raises(ClaimLostError):
        await lab.queue.report_progress(lost, 21, ALL_SEARCHES)


async def test_a_killed_run_does_not_go_on_with_other_content(lab: Lab) -> None:
    experiment_id = await lab.submit()
    claim = await lab.queue.claim()
    assert claim is not None
    await lab.queue.start(claim)
    await lab.expire_lease()
    await lab.change_source(fingerprint=fingerprint("v2", lab.settings))

    await lab.work()

    experiment = await lab.experiment(experiment_id)
    assert experiment.status is ExperimentStatus.FAILED
    assert "was ingested with other content" in (experiment.error or "")


async def test_an_experiment_that_keeps_killing_its_worker_is_given_up(lab: Lab) -> None:
    experiment_id = await lab.submit()
    for _ in range(3):
        assert await lab.queue.claim() is not None
        await lab.expire_lease()

    assert await lab.queue.claim() is None
    assert (await lab.experiment(experiment_id)).status is ExperimentStatus.FAILED


async def test_shutdown_gives_the_experiment_back(lab: Lab, before_search: dict[int, Hook]) -> None:
    reached = asyncio.Event()

    async def wait_for_shutdown() -> None:
        reached.set()
        await asyncio.Event().wait()

    before_search[5] = wait_for_shutdown
    experiment_id = await lab.submit()
    task = asyncio.create_task(lab.work())
    await reached.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    experiment = await lab.experiment(experiment_id)
    assert (experiment.status, experiment.attempts) == (ExperimentStatus.QUEUED, 0)
    assert experiment.claim_token is None


async def test_a_search_that_takes_too_long_fails_the_run(
    lab: Lab, before_search: dict[int, Hook]
) -> None:
    async def time_out() -> None:
        raise SearchTimeoutError

    before_search[1] = time_out
    experiment_id = await lab.submit()

    await lab.work()

    experiment = await lab.experiment(experiment_id)
    assert experiment.error == "The search for 'id-jitter' with 'Keyword' took too long"


async def test_the_worker_serves_both_queues(lab: Lab) -> None:
    document_id = await _upload(lab)
    experiment_id = await lab.submit()
    idle = asyncio.Event()

    async def nothing_left() -> bool:
        idle.set()
        return False

    steps = [*_steps(lab), nothing_left]

    worker = asyncio.create_task(work(steps, 0.01))
    try:
        async with asyncio.timeout(60):
            await idle.wait()
    finally:
        worker.cancel()

    assert (await lab.experiment(experiment_id)).status is ExperimentStatus.DONE
    async with lab.sessions() as session:
        assert (await session.get_one(Source, document_id)).status is SourceStatus.READY
