"""Limits on what one client, or many requests together, can make the service hold or do."""

import asyncio
import re
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import create_engine, text

from rankwise.api.app import create_app
from rankwise.config import Settings
from rankwise.db.models import SourceStatus
from rankwise.db.session import create_engine as create_async_engine
from rankwise.db.session import create_session_factory
from rankwise.ingest.pipeline import Pipeline
from rankwise.ingest.queue import JobQueue, submit_document
from tests.support.api import AUTHORIZED
from tests.support.hash_embedder import HashEmbedder

SLOTS = 2
HEADERS = {"content-type": "multipart/form-data; boundary=x"}
START = (
    b'--x\r\nContent-Disposition: form-data; name="file"; filename="%s.md"\r\n'
    b"Content-Type: text/markdown\r\n\r\n"
)
END = b"\r\n--x--\r\n"


@asynccontextmanager
async def _serve(settings: Settings) -> AsyncIterator[tuple[FastAPI, AsyncClient]]:
    app = create_app(settings, embedder=HashEmbedder())
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app), base_url="http://127.0.0.1", headers=AUTHORIZED
        ) as client,
    ):
        yield app, client


@pytest.fixture
def settings(database_url: str) -> Settings:
    return Settings(database_url=database_url, max_concurrent_uploads=SLOTS)


class SlowUpload:
    """An upload whose body stops in the middle until the test lets it go on."""

    def __init__(self, client: AsyncClient, name: str) -> None:
        self.started = asyncio.Event()
        self.resume = asyncio.Event()
        self.task = asyncio.create_task(
            client.post("/api/sources", content=self._body(name), headers=HEADERS)
        )

    async def _body(self, name: str) -> AsyncIterator[bytes]:
        yield START % name.encode() + b"first half, "
        self.started.set()
        await self.resume.wait()
        yield b"second half" + END


async def _upload(client: AsyncClient, name: str) -> tuple[Response, int]:
    """Return the answer and how many parts of the body were asked for."""
    parts = 0

    async def body() -> AsyncIterator[bytes]:
        nonlocal parts
        for part in (START % name.encode(), b"text", END):
            parts += 1
            yield part

    return await client.post("/api/sources", content=body(), headers=HEADERS), parts


async def test_uploads_beyond_the_limit_are_refused_before_they_are_read(
    settings: Settings,
) -> None:
    async with _serve(settings) as (_, client):
        waiting = [SlowUpload(client, f"slow{number}") for number in range(SLOTS)]
        for upload in waiting:
            await asyncio.wait_for(upload.started.wait(), 10)

        refused, parts = await _upload(client, "late")

        assert refused.status_code == 429
        assert refused.json()["error"]["code"] == "too_many_requests"
        assert int(refused.headers["retry-after"]) > 0
        assert parts == 0
        # A repository has a tiny body and needs no place.
        repository = {"kind": "repo", "uri": "https://github.com/a/b"}
        assert (await client.post("/api/sources", json=repository)).status_code == 202

        for upload in waiting:
            upload.resume.set()
        assert [(await upload.task).status_code for upload in waiting] == [202] * SLOTS
        assert (await _upload(client, "late"))[0].status_code == 202


async def test_a_cancelled_upload_frees_its_place(settings: Settings) -> None:
    async with _serve(settings) as (_, client):
        waiting = [SlowUpload(client, f"slow{number}") for number in range(SLOTS)]
        for upload in waiting:
            await asyncio.wait_for(upload.started.wait(), 10)
        assert (await _upload(client, "late"))[0].status_code == 429

        waiting[0].task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting[0].task

        assert (await _upload(client, "late"))[0].status_code == 202
        waiting[1].resume.set()
        await waiting[1].task


async def test_a_lost_connection_frees_its_place(settings: Settings) -> None:
    async with _serve(settings) as (app, client):
        for _ in range(SLOTS + 1):
            messages: Iterator[dict[str, Any]] = iter(
                [
                    {"type": "http.request", "body": START % b"gone", "more_body": True},
                    {"type": "http.disconnect"},
                ]
            )

            async def receive(messages: Iterator[dict[str, Any]] = messages) -> dict[str, Any]:
                return next(messages)

            async def send(_message: Any) -> None:
                """Nobody is there any more."""

            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "POST",
                "scheme": "http",
                "path": "/api/sources",
                "raw_path": b"/api/sources",
                "query_string": b"",
                "root_path": "",
                "headers": [
                    (b"host", b"127.0.0.1"),
                    (b"authorization", AUTHORIZED["Authorization"].encode()),
                    (b"content-type", HEADERS["content-type"].encode()),
                ],
                "client": ("127.0.0.1", 1),
                "server": ("127.0.0.1", 80),
            }
            await app(scope, receive, send)

        assert (await _upload(client, "next"))[0].status_code == 202


async def test_failed_uploads_free_their_places(settings: Settings) -> None:
    async with _serve(settings) as (_, client):
        for _ in range(SLOTS + 1):
            response = await client.post("/api/sources", files={"file": ("a.exe", b"MZ")})
            assert response.status_code == 415


async def test_an_upload_that_stalls_loses_its_place(settings: Settings) -> None:
    impatient = settings.model_copy(update={"upload_timeout_seconds": 0.2})
    async with _serve(impatient) as (_, client):
        stalled = SlowUpload(client, "stalled")

        response = await asyncio.wait_for(stalled.task, 10)

        assert response.status_code == 408
        assert response.json()["error"]["code"] == "request_timeout"


class Index:
    """Ingests documents one after another under a budget."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.engine = create_async_engine(settings.database_url)
        self.sessions = create_session_factory(self.engine)
        self.queue = JobQueue(self.sessions, lease_seconds=60, max_attempts=3)

    async def ingest(self, name: str, sections: int, **budget: int) -> tuple[str, str | None]:
        """Store a document with one chunk per section and return its status and error."""
        content = "".join(f"# {name} {number}\n\ntext\n\n" for number in range(sections))
        async with self.sessions.begin() as session:
            submitted = await submit_document(session, name=name, content=content.encode())
        claim = await self.queue.claim()
        assert claim is not None
        settings = self.settings.model_copy(update=budget)
        await Pipeline(settings, self.queue, HashEmbedder()).run(claim)
        async with self.sessions() as session:
            row = (
                await session.execute(
                    text("SELECT status, error FROM source WHERE id = :id"), {"id": submitted.id}
                )
            ).one()
        return row.status, row.error

    async def chunks(self) -> dict[str, int]:
        async with self.sessions() as session:
            rows = await session.execute(
                text("SELECT path, count(*) AS chunks FROM chunk GROUP BY path")
            )
            return {row.path: row.chunks for row in rows}


@pytest.fixture
async def index(database_url: str) -> AsyncIterator[Index]:
    index = Index(Settings(database_url=database_url))
    yield index
    await index.engine.dispose()


READY = (SourceStatus.READY, None)


async def test_the_index_has_a_budget_for_all_sources_together(index: Index) -> None:
    budget = {"max_index_chunks": 10}
    assert await index.ingest("a.md", 4, **budget) == READY
    assert await index.ingest("b.md", 4, **budget) == READY

    status, error = await index.ingest("c.md", 3, **budget)

    assert status == SourceStatus.FAILED
    assert error is not None
    assert re.search(r"index is full.*11 chunks.*10", error)
    assert await index.chunks() == {"a.md": 4, "b.md": 4}
    assert await index.ingest("c.md", 2, **budget) == READY


async def test_a_refused_update_leaves_the_old_version_searchable(index: Index) -> None:
    budget = {"max_index_chunks": 10}
    assert await index.ingest("a.md", 4, **budget) == READY
    assert await index.ingest("b.md", 5, **budget) == READY

    status, error = await index.ingest("b.md", 7, **budget)

    assert status == SourceStatus.FAILED
    assert error is not None
    assert "stays searchable" in error
    assert await index.chunks() == {"a.md": 4, "b.md": 5}
    # Its own old chunks do not count, so the same source may still grow up to the limit.
    assert await index.ingest("b.md", 6, **budget) == READY
    assert await index.chunks() == {"a.md": 4, "b.md": 6}


async def test_a_source_may_shrink_while_the_index_is_over_its_budget(index: Index) -> None:
    assert await index.ingest("a.md", 8) == READY
    assert await index.ingest("b.md", 8) == READY

    assert await index.ingest("a.md", 5, max_index_chunks=10) == READY
    assert (await index.ingest("a.md", 6, max_index_chunks=10))[0] == SourceStatus.FAILED
    assert await index.chunks() == {"a.md": 5, "b.md": 8}


async def test_the_index_has_a_budget_for_text(index: Index) -> None:
    assert await index.ingest("a.md", 4, max_index_bytes=400) == READY

    status, error = await index.ingest("b.md", 40, max_index_bytes=400)

    assert status == SourceStatus.FAILED
    assert error is not None
    assert "index is full" in error
    assert await index.chunks() == {"a.md": 4}


async def test_a_source_without_room_is_refused_before_the_long_work(
    index: Index, monkeypatch: pytest.MonkeyPatch
) -> None:
    def embed(*_: object) -> None:
        pytest.fail("embedding is the expensive part, and its result could not be stored")

    monkeypatch.setattr(HashEmbedder, "embed_documents", embed)

    status, error = await index.ingest("a.md", 11, max_index_chunks=10)

    assert status == SourceStatus.FAILED
    assert error is not None
    assert "index is full" in error


async def test_two_workers_cannot_exceed_the_budget_together(index: Index) -> None:
    for name in ("a.md", "b.md"):
        content = "".join(f"# {name} {number}\n\ntext\n\n" for number in range(6))
        async with index.sessions.begin() as session:
            await submit_document(session, name=name, content=content.encode())
    claims = [await index.queue.claim(), await index.queue.claim()]
    settings = index.settings.model_copy(update={"max_index_chunks": 10})

    await asyncio.gather(
        *(
            Pipeline(settings, index.queue, HashEmbedder()).run(claim)
            for claim in claims
            if claim is not None
        )
    )

    assert list((await index.chunks()).values()) == [6]


@pytest.mark.parametrize("path", ["/api/sources", "/api/experiments", "/api/eval-sets"])
async def test_a_slow_statement_ends(settings: Settings, path: str) -> None:
    impatient = settings.model_copy(update={"statement_timeout_seconds": 0.3})
    engine = create_engine(settings.database_url)
    async with _serve(impatient) as (_, client):
        with engine.connect() as blocker:
            blocker.execute(text("LOCK TABLE source, experiment, eval_set"))
            blocked = await asyncio.wait_for(client.get(path), 10)
        assert blocked.status_code == 503
        assert blocked.json()["error"]["code"] == "service_unavailable"
        assert int(blocked.headers["retry-after"]) > 0
        assert "SELECT" not in blocked.text
        assert (await client.get(path)).status_code == 200
    engine.dispose()
