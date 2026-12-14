import asyncio
import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from opentelemetry.trace import StatusCode
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from rankwise import telemetry
from rankwise.api import queue_depth
from rankwise.api.app import create_app
from rankwise.config import Settings
from rankwise.db.session import create_engine, create_session_factory
from rankwise.evaluation import runner
from rankwise.evaluation.runner import TIMING_PASSES
from rankwise.evaluation.variants import DEFAULT_VARIANTS
from rankwise.ingest.pipeline import Pipeline
from rankwise.ingest.queue import JobQueue, submit_document
from rankwise.search.models import SearchConfig, SearchMode
from rankwise.search.service import search
from tests.support.api import AUTHORIZED
from tests.support.corpus import Passage, add_source
from tests.support.evaluation import GOLDEN, Lab
from tests.support.hash_embedder import HashEmbedder
from tests.support.recorder import Recorder, labels

SECRET = "jitter"  # noqa: S105 - typed by the user and part of the text
PASSAGES = [
    Passage("a.py#retry", f"def retry(): sleep with {SECRET}", "a.py retry"),
    Passage("b.py#policy", "the retry policy of a client", "b.py policy"),
]
STAGES = {
    "keyword": {"keyword", "explain"},
    "vector": {"embed", "vector", "explain"},
    "hybrid": {"embed", "keyword", "vector", "fuse", "explain"},
}


@pytest.fixture
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(database_url)
    yield engine
    await engine.dispose()


@pytest.mark.parametrize("mode", STAGES)
async def test_a_search_is_one_trace_with_a_span_per_stage(
    mode: str, engine: AsyncEngine, database_url: str
) -> None:
    await add_source(engine, PASSAGES)
    app = create_app(Settings(database_url=database_url), embedder=HashEmbedder())
    recorder = Recorder()

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app), base_url="http://localhost", headers=AUTHORIZED
        ) as client,
    ):
        response = await client.get("/api/search", params={"q": SECRET, "mode": mode})

    assert response.status_code == 200
    assert response.json()["results"]
    request, search = recorder.span("GET /api/search"), recorder.span("search")
    stages = [span for span in recorder.spans() if span.name in STAGES["hybrid"]]
    assert {span.name for span in stages} == STAGES[mode]
    assert request.context is not None
    assert search.parent is not None
    assert search.context is not None
    assert search.parent.span_id == request.context.span_id
    fusion = "rrf" if mode == "hybrid" else "none"
    for span in stages:
        assert span.parent is not None
        assert span.parent.span_id == search.context.span_id
        assert span.attributes == {
            "search.stage": span.name,
            "search.mode": mode,
            "search.fusion": fusion,
        }
    assert SECRET not in json.dumps([span.to_json() for span in recorder.spans()])
    assert recorder.counts("rankwise.search.stage.duration") == {
        labels({"search.stage": stage, "search.mode": mode}): 1 for stage in STAGES[mode]
    }
    assert recorder.counts("rankwise.search.duration") == {
        labels({"search.mode": mode, "search.fusion": fusion, "outcome": "ok"}): 1
    }


async def test_a_search_that_is_too_slow_counts_as_a_timeout(
    engine: AsyncEngine, database_url: str
) -> None:
    await add_source(engine, PASSAGES)
    settings = Settings(database_url=database_url, search_timeout_seconds=0.001)
    app = create_app(settings, embedder=HashEmbedder())
    recorder = Recorder()

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app), base_url="http://localhost", headers=AUTHORIZED
        ) as client,
    ):
        response = await client.get("/api/search", params={"q": SECRET})

    assert response.status_code == 503
    (attributes,) = recorder.counts("rankwise.search.duration")
    assert ("outcome", "timeout") in attributes
    assert recorder.span("GET /api/search").status.status_code is StatusCode.ERROR


async def test_an_ingestion_is_one_trace_without_the_name_of_the_file(
    engine: AsyncEngine, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="rankwise")
    settings = Settings(demo_corpus_dir=tmp_path)
    sessions = create_session_factory(engine)
    queue = JobQueue(sessions, lease_seconds=60, max_attempts=3)
    pipeline = Pipeline(settings, queue, HashEmbedder())
    recorder = Recorder()

    async def ingest(content: bytes, name: str = f"{SECRET}.md") -> str:
        async with sessions.begin() as session:
            submission = await submit_document(session, name=name, content=content)
        claim = await queue.claim()
        assert claim is not None
        await pipeline.run(claim)
        return str(submission.id)

    source_id = await ingest(b"# Title\n\nSome text\n")

    run = recorder.span("ingest")
    assert run.attributes == {"source.id": source_id, "source.kind": "doc", "outcome": "ready"}
    assert run.context is not None
    for stage in ("fetch", "parse", "embed", "store"):
        span = recorder.span(stage)
        assert span.parent is not None
        assert span.parent.span_id == run.context.span_id
    assert sum(recorder.counts("rankwise.ingest.chunks").values()) == 1

    await ingest(b"# Title\n\nSome text\n")
    await ingest(b"%PDF-1.7 broken", name=f"{SECRET}.pdf")

    assert recorder.counts("rankwise.ingest.jobs") == {
        labels({"source.kind": "doc", "outcome": outcome}): 1
        for outcome in ("ready", "unchanged", "failed")
    }
    assert caplog.text
    assert SECRET not in caplog.text
    assert SECRET not in json.dumps([span.to_json() for span in recorder.spans()])


async def test_the_queue_is_measured(engine: AsyncEngine) -> None:
    assert await queue_depth.count_jobs(engine) == {"queued": 0, "running": 0}
    async with create_session_factory(engine).begin() as session:
        for name in ("a.md", "b.md"):
            await submit_document(session, name=name, content=b"text")

    assert await queue_depth.count_jobs(engine) == {"queued": 2, "running": 0}


async def test_a_broken_database_does_not_end_the_measuring(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = asyncio.Event()
    monkeypatch.setattr(queue_depth, "_INTERVAL_SECONDS", 0.01)
    monkeypatch.setattr(telemetry, "is_exporting", lambda: True)
    monkeypatch.setattr(telemetry, "record_queue", lambda _counts: recorded.set())
    async with engine.begin() as connection:
        await connection.execute(text("ALTER TABLE source RENAME TO hidden"))

    async with queue_depth.report_queue_depth(engine):
        await asyncio.sleep(0.2)
        assert not recorded.is_set()
        async with engine.begin() as connection:
            await connection.execute(text("ALTER TABLE hidden RENAME TO source"))
        await asyncio.wait_for(recorded.wait(), 5)


@pytest.fixture
async def lab(engine: AsyncEngine, database_url: str) -> Lab:
    return await Lab.create(Settings(database_url=database_url), engine)


async def test_an_experiment_is_one_trace_without_its_searches(
    lab: Lab, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="rankwise")
    recorder = Recorder()
    experiment_id = await lab.submit()

    await lab.work()

    run = recorder.span("experiment")
    assert run.attributes == {"experiment.id": str(experiment_id), "outcome": "done"}
    passes = [span.name for span in recorder.spans() if span is not run]
    assert passes == ["quality pass"] + ["timing pass"] * TIMING_PASSES
    assert recorder.counts("rankwise.experiment.duration") == {labels({"outcome": "done"}): 1}
    assert recorder.counts("rankwise.search.duration") == {}
    assert recorder.counts("rankwise.search.stage.duration") == {}
    _expect_no_names(recorder, caplog)

    # Searches outside of experiments are measured as before.
    config = SearchConfig(mode=SearchMode.KEYWORD)
    await search(lab.engine, None, "jitter", config)
    assert sum(recorder.counts("rankwise.search.duration").values()) == 1


async def test_a_run_that_steps_aside_is_no_error(
    lab: Lab, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="rankwise")
    monkeypatch.setattr(runner, "_REPORT_SECONDS", 0)
    await lab.submit()
    async with lab.sessions.begin() as session:
        await submit_document(session, name="a.md", content=b"text")
    recorder = Recorder()

    await lab.work()

    assert recorder.counts("rankwise.experiment.duration") == {
        labels({"outcome": "stepped_aside"}): 1
    }
    assert {span.status.status_code for span in recorder.spans()} == {StatusCode.UNSET}
    _expect_no_names(recorder, caplog)


async def test_a_failed_experiment_is_logged_without_its_message(
    lab: Lab, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="rankwise")
    async with lab.engine.begin() as connection:
        await connection.execute(text("DELETE FROM chunk WHERE chunk_key = 'c.py#parse'"))
    recorder = Recorder()
    experiment_id = await lab.submit()

    await lab.work()

    assert "c.py#parse" in ((await lab.experiment(experiment_id)).error or "")
    assert recorder.counts("rankwise.experiment.duration") == {labels({"outcome": "failed"}): 1}
    assert f"The experiment {experiment_id} failed" in caplog.text
    _expect_no_names(recorder, caplog)


def _expect_no_names(recorder: Recorder, caplog: pytest.LogCaptureFixture) -> None:
    written = caplog.text + json.dumps([span.to_json() for span in recorder.spans()])
    names = ["modes", "small", "'repo'", "c.py", *(query.query for query in GOLDEN.queries)]
    names += [query.id for query in GOLDEN.queries]
    names += [variant.label for variant in DEFAULT_VARIANTS]
    assert [name for name in names if name in written] == []


async def test_jobs_that_lose_their_worker_are_counted(lab: Lab) -> None:
    sources = JobQueue(lab.sessions, lease_seconds=60, max_attempts=2)
    async with lab.sessions.begin() as session:
        await submit_document(session, name="a.md", content=b"text")
    recorder = Recorder()

    async def lose(claim: object) -> None:
        assert claim is not None
        async with lab.engine.begin() as connection:
            await connection.execute(text("UPDATE source SET lease_expires_at = now()"))

    await lose(await sources.claim())
    assert recorder.counts("rankwise.job.expired_leases") == {}
    await lose(await sources.claim())
    assert await sources.claim() is None

    await lab.submit()
    assert await lab.queue.claim() is not None
    await lab.expire_lease()
    assert await lab.queue.claim() is not None

    assert recorder.counts("rankwise.job.expired_leases") == {
        labels({"job.type": job_type, "job.action": action}): 1
        for job_type, action in (
            ("ingestion", "retried"),
            ("ingestion", "given_up"),
            ("experiment", "retried"),
        )
    }
