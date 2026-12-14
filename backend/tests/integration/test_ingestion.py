import asyncio
import threading
import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from rankwise.config import Settings
from rankwise.db.models import Chunk, ChunkKind, Source, SourceStatus
from rankwise.db.session import create_engine, create_session_factory
from rankwise.embedding import FloatArray
from rankwise.ingest import pipeline as pipeline_module
from rankwise.ingest.errors import InterruptedFileError
from rankwise.ingest.isolation import ChunkedFile, IsolatedChunker
from rankwise.ingest.pipeline import Pipeline
from rankwise.ingest.queue import JobQueue, submit_document, submit_repository
from rankwise.ingest.worker import ingestion_step, work
from tests.support.git_repository import GitRepository
from tests.support.hash_embedder import HashEmbedder
from tests.support.pdf import make_pdf

SAMPLE = Path(__file__).parents[1] / "fixtures" / "sample_repo"
URI = "https://example.com/owner/repo"


class SwitchableEmbedder(HashEmbedder):
    """Can fail, or block until the test lets it go on."""

    def __init__(self) -> None:
        self.fail = False
        self.started = threading.Event()
        self.resume = threading.Event()
        self.resume.set()

    def embed_documents(self, texts: Sequence[str]) -> FloatArray:
        self.started.set()
        self.resume.wait(timeout=30)
        if self.fail:
            raise RuntimeError("secret internal detail")
        return super().embed_documents(texts)


@dataclass
class Harness:
    """Submits a source, runs the pipeline on it and shows what is stored."""

    settings: Settings
    sessions: async_sessionmaker[AsyncSession]
    queue: JobQueue
    embedder: SwitchableEmbedder
    repository: GitRepository

    def pipeline(self, settings: Settings | None = None) -> Pipeline:
        return Pipeline(
            settings or self.settings, self.queue, self.embedder, self.repository.resolve
        )

    async def submit(self, content: bytes | None = None, name: str = "notes.md") -> uuid.UUID:
        async with self.sessions.begin() as session:
            if content is not None:
                submission = await submit_document(session, name=name, content=content)
            else:
                submission = await submit_repository(
                    session, uri=URI, identity=URI, name="owner/repo"
                )
        return submission.id

    async def run(self, settings: Settings | None = None) -> None:
        claim = await self.queue.claim()
        assert claim is not None
        await self.pipeline(settings).run(claim)

    async def source(self, source_id: uuid.UUID) -> Source:
        async with self.sessions() as session:
            return await session.get_one(Source, source_id)

    async def chunks(self, source_id: uuid.UUID) -> dict[str, Chunk]:
        async with self.sessions() as session:
            rows = await session.scalars(select(Chunk).where(Chunk.source_id == source_id))
            return {chunk.chunk_key: chunk for chunk in rows}


@pytest.fixture
async def harness(database_url: str, tmp_path: Path) -> AsyncIterator[Harness]:
    engine = create_engine(database_url)
    sessions = create_session_factory(engine)
    yield Harness(
        settings=Settings(database_url=database_url),
        sessions=sessions,
        queue=JobQueue(sessions, lease_seconds=60, max_attempts=3),
        embedder=SwitchableEmbedder(),
        repository=GitRepository(tmp_path / "remote"),
    )
    await engine.dispose()


async def test_repository_becomes_embedded_chunks(harness: Harness) -> None:
    sha = harness.repository.commit(
        {
            path.relative_to(SAMPLE).as_posix(): path.read_bytes()
            for path in SAMPLE.rglob("*")
            if path.is_file()
        }
        | {"broken.py": b"def (:", "binary.txt": b"\xff\x00"}
    )
    source_id = await harness.submit()

    await harness.run()

    source = await harness.source(source_id)
    chunks = await harness.chunks(source_id)
    assert (source.status, source.stage, source.error) == (SourceStatus.READY, None, None)
    assert source.commit_sha == sha
    assert source.ingested_at is not None
    assert source.processed == source.total == len(chunks) == 45
    assert source.claim_token is None
    chunk = chunks["pkg/queue.py#Queue.drain"]
    assert (chunk.lang, chunk.kind, chunk.symbol) == ("python", ChunkKind.METHOD, "Queue.drain")
    assert (chunk.start_line, chunk.end_line) == (39, 39)
    assert chunk.text == "    async def drain(self) -> None: ..."
    async with harness.sessions() as session:
        vector = HashEmbedder().embed_query(f"{chunk.context_header}\n{chunk.text}")
        nearest = await session.scalar(
            select(Chunk.chunk_key).order_by(Chunk.embedding.cosine_distance(vector)).limit(1)
        )
    assert nearest == chunk.chunk_key


async def test_same_commit_changes_nothing(harness: Harness) -> None:
    harness.repository.commit({"a.py": b"def f(): ...\n"})
    source_id = await harness.submit()
    await harness.run()
    before, chunks = await harness.source(source_id), await harness.chunks(source_id)

    harness.embedder.fail = True
    assert await harness.submit() == source_id
    await harness.run()

    after = await harness.source(source_id)
    assert after.status is SourceStatus.READY
    assert (after.ingested_at, after.commit_sha) == (before.ingested_at, before.commit_sha)
    assert (after.processed, after.total) == (1, 1)
    stored = await harness.chunks(source_id)
    assert {c.id for c in stored.values()} == {c.id for c in chunks.values()}


async def test_new_commit_replaces_the_chunks(harness: Harness) -> None:
    harness.repository.commit({"a.py": b"def kept(): ...\ndef gone(): ...\n"})
    source_id = await harness.submit()
    await harness.run()

    sha = harness.repository.commit({"a.py": b"def kept(): return 1\ndef added(): ...\n"})
    await harness.submit()
    await harness.run()

    chunks = await harness.chunks(source_id)
    assert set(chunks) == {"a.py#kept", "a.py#added"}
    assert chunks["a.py#kept"].text == "def kept(): return 1"
    assert (await harness.source(source_id)).commit_sha == sha


async def test_other_chunking_settings_replace_the_chunks(harness: Harness) -> None:
    content = b"# Title\n\n" + b"word word word\n\n" * 50
    source_id = await harness.submit(content)
    await harness.run()
    assert len(await harness.chunks(source_id)) == 1

    smaller = Settings(
        database_url=harness.settings.database_url, chunk_max_chars=300, chunk_overlap=50
    )
    await harness.submit(content)
    await harness.run(smaller)

    assert len(await harness.chunks(source_id)) > 1


async def test_failed_update_keeps_the_old_chunks_and_hides_the_cause(harness: Harness) -> None:
    harness.repository.commit({"a.py": b"def old(): ...\n"})
    source_id = await harness.submit()
    await harness.run()

    harness.repository.commit({"a.py": b"def new(): ...\n"})
    harness.embedder.fail = True
    await harness.submit()
    await harness.run()

    source = await harness.source(source_id)
    assert source.status is SourceStatus.FAILED
    assert source.error == "Ingestion failed because of an internal error"
    assert set(await harness.chunks(source_id)) == {"a.py#old"}

    harness.embedder.fail = False
    await harness.submit()
    await harness.run()

    assert set(await harness.chunks(source_id)) == {"a.py#new"}


async def test_documents(harness: Harness) -> None:
    markdown = await harness.submit(b"# Retry\n\nWait longer each time.\n", "retry.md")
    pdf = await harness.submit(make_pdf(["exponential backoff"]), "paper.pdf")
    await harness.run()
    await harness.run()

    assert set(await harness.chunks(markdown)) == {"retry.md#retry#1"}
    assert set(await harness.chunks(pdf)) == {"paper.pdf#document#1"}
    assert (await harness.source(pdf)).commit_sha is None


@pytest.mark.parametrize(
    ("content", "name", "error"),
    [
        (b"%PDF-1.7 nonsense", "a.pdf", "The PDF is damaged and cannot be read"),
        (b" \n\n", "a.md", "The source contains no text to index"),
        (make_pdf([""]), "scan.pdf", "The source contains no text to index"),
    ],
)
async def test_unusable_document_fails(
    harness: Harness, content: bytes, name: str, error: str
) -> None:
    source_id = await harness.submit(content, name)

    await harness.run()

    source = await harness.source(source_id)
    assert (source.status, source.error) == (SourceStatus.FAILED, error)


async def test_source_with_too_many_chunks_fails(harness: Harness) -> None:
    harness.repository.commit({"a.py": b"def f(): ...\n" * 2, "b.py": b"def f(): ...\n" * 2})
    source_id = await harness.submit()

    await harness.run(Settings(database_url=harness.settings.database_url, max_source_chunks=3))

    assert (await harness.source(source_id)).error == "The source has more than 3 chunks"


async def test_job_time_limit(harness: Harness) -> None:
    source_id = await harness.submit(b"text", "a.md")

    await harness.run(
        Settings(database_url=harness.settings.database_url, job_timeout_seconds=0.001)
    )

    assert (await harness.source(source_id)).error == "Ingestion took too long"


async def test_replaced_document_is_not_overwritten_by_the_old_job(harness: Harness) -> None:
    source_id = await harness.submit(b"# Old\n\ntext\n")
    harness.embedder.resume.clear()
    old_run = asyncio.create_task(harness.run())
    await asyncio.to_thread(harness.embedder.started.wait, 30)

    await harness.submit(b"# New\n\ntext\n")
    harness.embedder.resume.set()
    await old_run
    assert await harness.chunks(source_id) == {}
    assert (await harness.source(source_id)).status is SourceStatus.QUEUED

    await harness.run()
    assert set(await harness.chunks(source_id)) == {"notes.md#new#1"}


async def test_stopping_the_worker_gives_the_source_back(harness: Harness) -> None:
    source_id = await harness.submit(b"# Title\n\ntext\n")
    harness.embedder.resume.clear()
    worker = asyncio.create_task(work([ingestion_step(harness.queue, harness.pipeline())], 0.01))
    await asyncio.to_thread(harness.embedder.started.wait, 30)

    worker.cancel()
    with pytest.raises(asyncio.CancelledError):
        await worker
    harness.embedder.resume.set()

    source = await harness.source(source_id)
    assert (source.status, source.attempts) == (SourceStatus.QUEUED, 0)


async def test_worker_drains_the_queue(harness: Harness) -> None:
    ids = [await harness.submit(b"# Title\n\ntext\n", f"{i}.md") for i in range(3)]
    worker = asyncio.create_task(work([ingestion_step(harness.queue, harness.pipeline())], 0.01))

    async with asyncio.timeout(60):
        while {(await harness.source(i)).status for i in ids} != {SourceStatus.READY}:  # noqa: ASYNC110 - the state is in the database
            await asyncio.sleep(0.05)

    worker.cancel()
    with pytest.raises(asyncio.CancelledError):
        await worker


async def test_a_commit_pushed_during_the_run_is_ingested_after_it(harness: Harness) -> None:
    harness.repository.commit({"a.py": b"def old(): ...\n"})
    source_id = await harness.submit()
    harness.embedder.resume.clear()
    first_run = asyncio.create_task(harness.run())
    await asyncio.to_thread(harness.embedder.started.wait, 30)

    sha = harness.repository.commit({"a.py": b"def new(): ...\n"})
    await harness.submit()
    harness.embedder.resume.set()
    await first_run
    assert set(await harness.chunks(source_id)) == {"a.py#old"}

    await harness.run()

    assert set(await harness.chunks(source_id)) == {"a.py#new"}
    assert (await harness.source(source_id)).commit_sha == sha
    assert await harness.queue.claim() is None


@pytest.fixture
def interruptions(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """How often chunking each path is cut short before it works, as on a busy machine."""
    remaining: dict[str, int] = {}

    class FlakyChunker(IsolatedChunker):
        def chunk(self, path: str, data: bytes) -> ChunkedFile:
            if remaining.get(path, 0) > 0:
                remaining[path] -= 1
                raise InterruptedFileError("The file took too long to process")
            return super().chunk(path, data)

    monkeypatch.setattr(pipeline_module, "IsolatedChunker", FlakyChunker)
    return remaining


FILES = {"README.md": b"# Title\n\ntext\n", "a.py": b"def f(): ...\n"}


async def test_an_interrupted_file_is_tried_again(
    harness: Harness, interruptions: dict[str, int]
) -> None:
    harness.repository.commit(FILES)
    interruptions["a.py"] = 2
    source_id = await harness.submit()

    await harness.run()

    source = await harness.source(source_id)
    assert set(await harness.chunks(source_id)) == {"README.md#title#1", "a.py#f"}
    assert (source.status, source.error) == (SourceStatus.READY, None)
    assert source.fingerprint is not None


async def test_an_incomplete_revision_is_served_and_processed_again(
    harness: Harness, interruptions: dict[str, int]
) -> None:
    sha = harness.repository.commit(FILES)
    interruptions["a.py"] = 1000
    source_id = await harness.submit()

    await harness.run()

    source = await harness.source(source_id)
    assert set(await harness.chunks(source_id)) == {"README.md#title#1"}
    assert (source.status, source.commit_sha) == (SourceStatus.READY, sha)
    assert source.error == "1 file could not be processed in time. Submit the source again to retry"

    interruptions.clear()
    await harness.submit()
    await harness.run()

    source = await harness.source(source_id)
    assert set(await harness.chunks(source_id)) == {"README.md#title#1", "a.py#f"}
    assert (source.status, source.error) == (SourceStatus.READY, None)


async def test_interruptions_of_every_file_keep_the_old_chunks(
    harness: Harness, interruptions: dict[str, int]
) -> None:
    harness.repository.commit(FILES)
    source_id = await harness.submit()
    await harness.run()
    before = await harness.chunks(source_id)

    harness.repository.commit({"a.py": b"def g(): ...\n"})
    interruptions.update(dict.fromkeys(FILES, 1000))
    await harness.submit()
    await harness.run()

    source = await harness.source(source_id)
    assert source.status is SourceStatus.FAILED
    assert set(await harness.chunks(source_id)) == set(before)


async def test_an_interrupted_document_fails(
    harness: Harness, interruptions: dict[str, int]
) -> None:
    interruptions["notes.md"] = 1000
    source_id = await harness.submit(b"text")

    await harness.run()

    source = await harness.source(source_id)
    assert (source.status, source.error) == (
        SourceStatus.FAILED,
        "The file took too long to process",
    )


async def test_a_higher_file_limit_adds_the_files_it_admits(harness: Harness) -> None:
    harness.repository.commit({**FILES, "large.py": b"def large(): ...\n" + b"# x\n" * 1000})
    source_id = await harness.submit()
    small = harness.settings.model_copy(update={"max_repo_file_bytes": 1000})
    await harness.run(small)
    assert "large.py#large" not in await harness.chunks(source_id)

    await harness.submit()
    await harness.run()

    assert "large.py#large" in await harness.chunks(source_id)


async def test_source_with_too_much_text_fails(harness: Harness) -> None:
    harness.repository.commit(FILES)
    source_id = await harness.submit()

    await harness.run(harness.settings.model_copy(update={"max_source_bytes": 300}))

    assert (await harness.source(source_id)).error == "The source has too much text to index"
