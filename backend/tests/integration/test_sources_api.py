import asyncio
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient, Response

from rankwise.api.app import create_app
from rankwise.cli import main
from rankwise.config import Settings
from rankwise.db.session import create_engine, create_session_factory
from rankwise.ingest.pipeline import Pipeline
from rankwise.ingest.queue import JobQueue
from tests.support.api import AUTHORIZED
from tests.support.hash_embedder import HashEmbedder

MAX_UPLOAD_BYTES = 100_000


@pytest.fixture
def settings(database_url: str) -> Settings:
    return Settings(database_url=database_url, max_upload_bytes=MAX_UPLOAD_BYTES)


@asynccontextmanager
async def _connect(settings: Settings) -> AsyncIterator[AsyncClient]:
    app = create_app(settings, embedder=HashEmbedder())
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app), base_url="http://localhost", headers=AUTHORIZED
        ) as client,
    ):
        yield client


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[AsyncClient]:
    async with _connect(settings) as client:
        yield client


async def _work_once(settings: Settings) -> None:
    engine = create_engine(settings.database_url)
    queue = JobQueue(create_session_factory(engine), lease_seconds=60, max_attempts=3)
    claim = await queue.claim()
    assert claim is not None
    await Pipeline(settings, queue, HashEmbedder()).run(claim)
    await engine.dispose()


async def _upload(client: AsyncClient, name: str, content: bytes) -> Response:
    return await client.post("/api/sources", files={"file": (name, content)})


async def test_cross_site_upload_leaves_the_sources_unchanged(client: AsyncClient) -> None:
    files = {"file": ("notes.md", b"# Notes\n\nText.\n")}
    response = await client.post(
        "/api/sources",
        files=files,
        headers={"Origin": "http://other.example", "Sec-Fetch-Site": "cross-site"},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "cross_site_request"
    assert (await client.get("/api/sources")).json() == {"items": []}
    accepted = await client.post(
        "/api/sources", files=files, headers={"Origin": "http://localhost"}
    )
    assert accepted.status_code == 202


async def test_repository_submission(client: AsyncClient) -> None:
    body = {"kind": "repo", "uri": "https://github.com/Owner/Repo.git"}
    first = await client.post("/api/sources", json=body)
    second = await client.post(
        "/api/sources", json={"kind": "repo", "uri": "https://github.com/owner/repo/"}
    )

    assert first.status_code == second.status_code == 202
    assert first.json() == second.json() == {"id": first.json()["id"], "status": "queued"}
    listed = (await client.get("/api/sources")).json()
    assert listed == {
        "items": [
            {
                "id": first.json()["id"],
                "kind": "repo",
                "uri": "https://github.com/Owner/Repo.git",
                "name": "Owner/Repo",
                "commit_sha": None,
                "ingested_at": None,
                "status": "queued",
                "error": None,
                "chunk_count": 0,
                "languages": {},
            }
        ]
    }


async def test_document_from_upload_to_ready(client: AsyncClient, settings: Settings) -> None:
    response = await _upload(client, "C:\\docs\\notes.md", b"# A\n\none\n\n# B\n\ntwo\n")
    assert response.status_code == 202
    url = f"/api/sources/{response.json()['id']}"
    assert (await client.get(f"{url}/status")).json() == {
        "id": response.json()["id"],
        "status": "queued",
        "stage": None,
        "processed": 0,
        "total": 0,
        "error": None,
        "chunks_by_kind": {},
    }

    await _work_once(settings)

    status = (await client.get(f"{url}/status")).json()
    assert (status["status"], status["processed"], status["total"]) == ("ready", 2, 2)
    assert status["chunks_by_kind"] == {"section": 2}
    source = (await client.get(url)).json()
    assert (source["kind"], source["name"], source["uri"]) == (
        "doc",
        "notes.md",
        "upload:notes.md",
    )
    assert (source["chunk_count"], source["languages"]) == (2, {"markdown": 2})
    assert source["ingested_at"] is not None
    assert (await client.get("/api/sources")).json() == {"items": [source]}


@pytest.mark.parametrize(
    "body",
    [
        '{"kind": "repo", "uri": "http://github.com/a/b"}',
        '{"kind": "repo", "uri": "https://user:secret@github.com/a/b"}',
        '{"kind": "repo", "uri": "https://127.0.0.1/a/b"}',
        '{"kind": "repo", "uri": "bundled:resilience"}',
        '{"kind": "doc", "uri": "https://github.com/a/b"}',
        '{"kind": "repo"}',
        '{"kind": "repo", "uri": "https://github.com/a/b", "name": "x"}',
        "[]",
        "{",
    ],
)
async def test_invalid_repository_submission(client: AsyncClient, body: str) -> None:
    response = await client.post(
        "/api/sources", content=body, headers={"content-type": "application/json"}
    )

    assert response.status_code == 422
    assert set(response.json()["error"]) == {"code", "message"}
    assert "secret" not in response.text
    assert (await client.get("/api/sources")).json() == {"items": []}


@pytest.mark.parametrize(
    ("name", "content", "status"),
    [
        ("a.exe", b"MZ", 415),
        ("noextension", b"text", 415),
        ("a.md", b"", 422),
        ("a.md", b"\xff\xfe", 422),
        ("a.pdf", b"not a pdf", 422),
        ("a" * 200 + ".md", b"text", 422),
        ("a.md", b"x" * (MAX_UPLOAD_BYTES + 1), 413),
    ],
)
async def test_invalid_upload(client: AsyncClient, name: str, content: bytes, status: int) -> None:
    response = await _upload(client, name, content)

    assert response.status_code == status
    assert set(response.json()["error"]) == {"code", "message"}
    assert (await client.get("/api/sources")).json() == {"items": []}


async def test_upload_is_cut_off_while_it_arrives(client: AsyncClient) -> None:
    sent = 0

    async def endless() -> AsyncIterator[bytes]:
        nonlocal sent
        yield (
            b'--x\r\nContent-Disposition: form-data; name="file"; filename="a.md"\r\n'
            b"Content-Type: text/markdown\r\n\r\n"
        )
        while sent < 100 * MAX_UPLOAD_BYTES:
            sent += 10_000
            yield b"x" * 10_000

    response = await client.post(
        "/api/sources",
        content=endless(),
        headers={"content-type": "multipart/form-data; boundary=x"},
    )

    assert response.status_code == 413
    assert sent < 2 * MAX_UPLOAD_BYTES


@pytest.mark.parametrize(
    ("headers", "content", "status"),
    [
        ({"content-type": "text/plain"}, b"hello", 415),
        ({}, b"", 415),
        ({"content-type": "multipart/form-data"}, b"hello", 400),
        ({"content-type": "application/json"}, b" " * 20_000, 413),
    ],
)
async def test_unreadable_request(
    client: AsyncClient, headers: dict[str, str], content: bytes, status: int
) -> None:
    response = await client.post("/api/sources", content=content, headers=headers)

    assert response.status_code == status
    assert set(response.json()["error"]) == {"code", "message"}


@pytest.mark.parametrize("suffix", ["", "/status"])
async def test_unknown_source(client: AsyncClient, suffix: str) -> None:
    missing = await client.get(f"/api/sources/00000000-0000-0000-0000-000000000000{suffix}")
    malformed = await client.get(f"/api/sources/nonsense{suffix}")

    assert (missing.status_code, missing.json()["error"]["code"]) == (404, "not_found")
    assert malformed.status_code == 422


def test_seed_demo_queues_the_corpus_once(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("RANKWISE_DATABASE_URL", settings.database_url)

    main(["seed-demo"])
    main(["seed-demo"])

    lines = capsys.readouterr().out.splitlines()
    assert lines[:3] == lines[3:]
    assert lines[0].startswith("resilience: queued as source ")


async def test_demo_corpus_is_ingested(client: AsyncClient, settings: Settings) -> None:
    from rankwise.ingest.demo import DEMO_NAME, DEMO_URI
    from rankwise.ingest.queue import submit_repository

    engine = create_engine(settings.database_url)
    async with create_session_factory(engine).begin() as session:
        await submit_repository(session, uri=DEMO_URI, identity=DEMO_URI, name=DEMO_NAME)
    await engine.dispose()
    corpus = Path(__file__).parents[3] / "demo" / "corpus"

    await _work_once(settings.model_copy(update={"demo_corpus_dir": corpus}))

    (source,) = (await client.get("/api/sources")).json()["items"]
    assert (source["name"], source["status"]) == ("resilience", "ready")
    assert set(source["languages"]) == {"go", "java", "markdown", "python", "typescript"}
    assert source["chunk_count"] > 1000


async def _submit(client: AsyncClient, name: str) -> Response:
    return await client.post(
        "/api/sources", json={"kind": "repo", "uri": f"https://github.com/a/{name}"}
    )


async def test_the_number_of_unfinished_jobs_is_limited(settings: Settings) -> None:
    async with _connect(settings.model_copy(update={"max_unfinished_jobs": 2})) as client:
        assert (await _upload(client, "a.md", b"text")).status_code == 202
        assert (await _submit(client, "one")).status_code == 202

        refused = [await _submit(client, "two"), await _upload(client, "b.md", b"text")]

        for response in refused:
            assert response.status_code == 429
            assert response.json()["error"]["code"] == "too_many_requests"
            assert int(response.headers["retry-after"]) > 0
        # What is already waiting needs no new place.
        assert (await _submit(client, "one")).status_code == 202
        assert (await _upload(client, "a.md", b"other text")).status_code == 202
        assert len((await client.get("/api/sources")).json()["items"]) == 2

        await _work_once(settings)
        assert (await _submit(client, "two")).status_code == 202


async def test_the_stored_upload_bytes_are_limited(settings: Settings) -> None:
    async with _connect(settings.model_copy(update={"max_stored_upload_bytes": 100})) as client:
        assert (await _upload(client, "a.md", b"a" * 60)).status_code == 202

        refused = await _upload(client, "b.md", b"b" * 41)

        assert refused.status_code == 507
        assert refused.json()["error"]["code"] == "insufficient_storage"
        assert (await _upload(client, "b.md", b"b" * 40)).status_code == 202
        # A replacement counts instead of what it replaces.
        assert (await _upload(client, "a.md", b"c" * 60)).status_code == 202
        assert (await _upload(client, "a.md", b"c" * 61)).status_code == 507
        assert (await _submit(client, "repository")).status_code == 202


@pytest.mark.parametrize(
    ("limits", "refusal"),
    [({"max_unfinished_jobs": 3}, 429), ({"max_stored_upload_bytes": 30}, 507)],
)
async def test_concurrent_uploads_cannot_exceed_a_limit(
    settings: Settings, limits: dict[str, int], refusal: int
) -> None:
    # Enough places for all of them, so that only the limits in the database are left.
    roomy = settings.model_copy(update=limits | {"max_concurrent_uploads": 12})
    async with _connect(roomy) as client:
        responses = await asyncio.gather(
            *(_upload(client, f"{number}.md", b"x" * 10) for number in range(12))
        )

    assert Counter(response.status_code for response in responses) == {202: 3, refusal: 9}


async def test_the_bytes_of_a_failed_upload_are_dropped(settings: Settings) -> None:
    limited = settings.model_copy(update={"max_stored_upload_bytes": 100})
    async with _connect(limited) as client:
        broken = b"%PDF-" + b"x" * 90
        source = (await _upload(client, "a.pdf", broken)).json()
        assert (await _upload(client, "b.md", b"b" * 90)).status_code == 507

        await _work_once(settings)

        status = (await client.get(f"/api/sources/{source['id']}/status")).json()
        assert status["status"] == "failed"
        assert (await _upload(client, "b.md", b"b" * 90)).status_code == 202
        await _work_once(settings)
        # The bytes of a document that is ready stay.
        assert (await _upload(client, "a.pdf", broken)).status_code == 507


async def test_the_bytes_are_kept_for_a_run_that_was_asked_for_meanwhile(
    client: AsyncClient, settings: Settings
) -> None:
    broken = b"%PDF-" + b"x" * 90
    source = (await _upload(client, "a.pdf", broken)).json()
    engine = create_engine(settings.database_url)
    queue = JobQueue(create_session_factory(engine), lease_seconds=60, max_attempts=3)
    claim = await queue.claim()
    assert claim is not None
    assert (await _upload(client, "a.pdf", broken)).json()["status"] == "running"
    await queue.fail(claim, "broken")
    await engine.dispose()

    await _work_once(settings)

    status = (await client.get(f"/api/sources/{source['id']}/status")).json()
    assert (status["status"], status["error"]) == (
        "failed",
        "The PDF is damaged and cannot be read",
    )


def test_a_full_queue_does_not_keep_the_demo_out(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The worker starts after the demo was queued, so a refusal would stop it from working."""
    monkeypatch.setenv("RANKWISE_DATABASE_URL", settings.database_url)
    monkeypatch.setenv("RANKWISE_MAX_UNFINISHED_JOBS", "1")

    async def fill() -> None:
        async with _connect(Settings()) as client:
            assert (await _submit(client, "one")).status_code == 202
            assert (await _submit(client, "two")).status_code == 429

    asyncio.run(fill(), loop_factory=asyncio.SelectorEventLoop)
    main(["seed-demo"])

    assert capsys.readouterr().out.startswith("resilience: queued")


async def test_a_source_stays_searchable_while_it_is_updated_and_after_a_failed_update(
    client: AsyncClient, settings: Settings
) -> None:
    async def found() -> list[str]:
        body = (await client.get("/api/search", params={"q": "old new", "mode": "keyword"})).json()
        return [result["text"] for result in body["results"]]

    source_id = (await _upload(client, "notes.md", b"old\n")).json()["id"]
    assert await found() == []
    await _work_once(settings)
    assert await found() == ["old"]

    await _upload(client, "notes.md", b"new " * 100)
    assert await found() == ["old"]
    await _work_once(settings.model_copy(update={"max_source_bytes": 100}))

    assert await found() == ["old"]
    listed = (await client.get("/api/sources")).json()["items"]
    assert listed == [(await client.get(f"/api/sources/{source_id}")).json()]
    assert (listed[0]["status"], listed[0]["chunk_count"]) == ("failed", 1)
    assert listed[0]["error"] == "The file produces too many chunks"

    await _upload(client, "notes.md", b"new\n")
    assert (await client.get(f"/api/sources/{source_id}")).json()["error"] is None
    await _work_once(settings)
    assert await found() == ["new"]


def test_seeding_again_leaves_an_unchanged_corpus_alone(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Compose seeds on every start. A queued source would interrupt a running experiment."""
    corpus = Path(__file__).parents[3] / "demo" / "corpus"
    monkeypatch.setenv("RANKWISE_DATABASE_URL", settings.database_url)
    monkeypatch.setenv("RANKWISE_DEMO_CORPUS_DIR", str(corpus))
    main(["seed-demo"])

    async def ingest() -> None:
        await _work_once(settings.model_copy(update={"demo_corpus_dir": corpus}))

    async def read() -> Any:
        async with _connect(settings) as client:
            return (await client.get("/api/sources")).json()["items"]

    asyncio.run(ingest(), loop_factory=asyncio.SelectorEventLoop)
    (before,) = asyncio.run(read(), loop_factory=asyncio.SelectorEventLoop)
    capsys.readouterr()

    main(["seed-demo"])

    assert before["status"] == "ready"
    assert asyncio.run(read(), loop_factory=asyncio.SelectorEventLoop) == [before]
    assert capsys.readouterr().out.startswith(f"resilience: ready as source {before['id']}")

    # Other settings give other chunks, so this is a change.
    monkeypatch.setenv("RANKWISE_CHUNK_MAX_CHARS", "1000")
    main(["seed-demo"])
    (after,) = asyncio.run(read(), loop_factory=asyncio.SelectorEventLoop)
    assert (after["status"], after["chunk_count"]) == ("queued", before["chunk_count"])
