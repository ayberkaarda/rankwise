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
from rankwise.ingest.pipeline import Pipeline
from rankwise.ingest.queue import JobQueue, submit_document
from tests.support.corpus import Passage, add_source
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
        AsyncClient(transport=ASGITransport(app), base_url="http://test") as client,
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
        AsyncClient(transport=ASGITransport(app), base_url="http://test") as client,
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
