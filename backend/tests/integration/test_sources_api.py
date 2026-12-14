from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient, Response

from rankwise.api.app import create_app
from rankwise.cli import main
from rankwise.config import Settings
from rankwise.db.session import create_engine, create_session_factory
from rankwise.ingest.pipeline import Pipeline
from rankwise.ingest.queue import JobQueue
from tests.support.hash_embedder import HashEmbedder

MAX_UPLOAD_BYTES = 100_000


@pytest.fixture
def settings(database_url: str) -> Settings:
    return Settings(database_url=database_url, max_upload_bytes=MAX_UPLOAD_BYTES)


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[AsyncClient]:
    app = create_app(settings, embedder=HashEmbedder())
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://test") as client,
    ):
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

    first, second = capsys.readouterr().out.splitlines()
    assert first == second
    assert first.startswith("resilience: queued as source ")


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
