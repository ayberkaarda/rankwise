import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from rankwise.db.models import Chunk, IngestStage, Source, SourceStatus
from rankwise.db.session import create_engine, create_session_factory
from rankwise.ingest.queue import (
    Claim,
    JobQueue,
    Submission,
    submit_document,
    submit_repository,
)
from rankwise.jobs import ClaimLostError
from tests.support.hash_embedder import HashEmbedder

type Sessions = async_sessionmaker[AsyncSession]

IDENTITY = "https://example.com/owner/repo"


@pytest.fixture
async def sessions(database_url: str) -> AsyncIterator[Sessions]:
    engine = create_engine(database_url)
    yield create_session_factory(engine)
    await engine.dispose()


@pytest.fixture
def queue(sessions: Sessions) -> JobQueue:
    return JobQueue(sessions, lease_seconds=60, max_attempts=2)


async def _submit(sessions: Sessions, uri: str = IDENTITY) -> Submission:
    async with sessions.begin() as session:
        identity = uri.removesuffix(".git")
        return await submit_repository(session, uri=uri, identity=identity, name="repo")


async def _upload(sessions: Sessions, content: bytes) -> Submission:
    async with sessions.begin() as session:
        return await submit_document(session, name="a.md", content=content)


async def _source(sessions: Sessions, source_id: uuid.UUID) -> Source:
    async with sessions() as session:
        return await session.get_one(Source, source_id)


async def _change(sessions: Sessions, **values: Any) -> None:
    async with sessions.begin() as session:
        await session.execute(update(Source).values(**values))


async def test_concurrent_submissions_create_one_source(sessions: Sessions) -> None:
    uris = [IDENTITY, f"{IDENTITY}.git"] * 5

    submissions = await asyncio.gather(*(_submit(sessions, uri) for uri in uris))

    assert len({submission.id for submission in submissions}) == 1
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Source)) == 1


async def test_concurrent_uploads_create_one_source(sessions: Sessions) -> None:
    submissions = await asyncio.gather(*(_upload(sessions, b"%d" % i) for i in range(8)))

    assert len({submission.id for submission in submissions}) == 1


async def test_concurrent_workers_never_share_a_source(sessions: Sessions, queue: JobQueue) -> None:
    expected = {(await _submit(sessions, f"{IDENTITY}{i}")).id for i in range(3)}

    claims = await asyncio.gather(*(queue.claim() for _ in range(6)))

    claimed = [claim.source_id for claim in claims if claim is not None]
    # A worker may find nothing while others hold the row it would have taken.
    assert len(claimed) == len(set(claimed))
    while claim := await queue.claim():
        claimed.append(claim.source_id)
    assert sorted(claimed) == sorted(expected)


async def test_sources_are_claimed_in_submission_order(sessions: Sessions, queue: JobQueue) -> None:
    first = await _submit(sessions, f"{IDENTITY}1")
    second = await _submit(sessions, f"{IDENTITY}2")

    claims = [await queue.claim(), await queue.claim(), await queue.claim()]

    assert [claim and claim.source_id for claim in claims] == [first.id, second.id, None]


async def test_resubmitting_leaves_a_running_repository_alone(
    sessions: Sessions, queue: JobQueue
) -> None:
    await _submit(sessions)
    claim = await queue.claim()
    assert claim is not None

    assert (await _submit(sessions)).status is SourceStatus.RUNNING

    await queue.report_progress(claim, IngestStage.PARSE, 1, 2)


@pytest.mark.parametrize("outcome", ["ready", "failed", "confirmed", "abandoned"])
async def test_resubmitting_while_running_queues_exactly_one_more_run(
    sessions: Sessions, queue: JobQueue, outcome: str
) -> None:
    submission = await _submit(sessions)
    claim = await queue.claim()
    assert claim is not None
    for _ in range(3):
        assert (await _submit(sessions)).status is SourceStatus.RUNNING

    if outcome == "ready":
        await queue.replace_chunks(
            claim, strategy="default", rows=[], commit_sha="a", fingerprint="a"
        )
    elif outcome == "failed":
        await queue.fail(claim, "broken")
    elif outcome == "confirmed":
        await queue.confirm(claim)
    else:
        await _change(sessions, lease_expires_at=func.now(), attempts=2)

    follow_up = await queue.claim()
    assert follow_up is not None
    assert (await _source(sessions, submission.id)).attempts == 1
    await queue.confirm(follow_up)
    assert await queue.claim() is None
    assert (await _source(sessions, submission.id)).status is SourceStatus.READY


async def test_a_run_that_starts_later_covers_earlier_resubmissions(
    sessions: Sessions, queue: JobQueue
) -> None:
    await _submit(sessions)
    claim = await queue.claim()
    assert claim is not None
    await _submit(sessions)
    await queue.release(claim)

    claim = await queue.claim()
    assert claim is not None
    await queue.confirm(claim)

    assert await queue.claim() is None


async def test_resubmitting_a_failed_repository_clears_the_error(
    sessions: Sessions, queue: JobQueue
) -> None:
    submission = await _submit(sessions)
    claim = await queue.claim()
    assert claim is not None
    await queue.fail(claim, "broken")
    assert (await _source(sessions, submission.id)).error == "broken"

    assert (await _submit(sessions)).status is SourceStatus.QUEUED

    source = await _source(sessions, submission.id)
    assert (source.error, source.attempts) == (None, 0)


async def test_abandoned_source_is_taken_over_and_its_worker_is_shut_out(
    sessions: Sessions, queue: JobQueue
) -> None:
    await _submit(sessions)
    lost = await queue.claim()
    assert lost is not None
    assert await queue.claim() is None
    await _change(sessions, lease_expires_at=func.now())

    current = await queue.claim()

    assert current is not None
    assert current.source_id == lost.source_id
    for action in (
        queue.extend_lease(lost),
        queue.report_progress(lost, IngestStage.EMBED, 1, 2),
        queue.confirm(lost),
        queue.fail(lost, "late"),
        queue.release(lost),
        queue.replace_chunks(lost, strategy="default", rows=[], commit_sha="a", fingerprint="a"),
    ):
        with pytest.raises(ClaimLostError):
            await action
    await queue.extend_lease(current)
    assert (await _source(sessions, current.source_id)).status is SourceStatus.RUNNING


async def test_extended_lease_keeps_the_claim(sessions: Sessions, queue: JobQueue) -> None:
    await _submit(sessions)
    claim = await queue.claim()
    assert claim is not None
    await _change(sessions, lease_expires_at=func.now())

    await queue.extend_lease(claim)

    assert await queue.claim() is None


async def test_source_that_keeps_stopping_its_worker_fails(
    sessions: Sessions, queue: JobQueue
) -> None:
    submission = await _submit(sessions)
    for _ in range(2):
        assert await queue.claim() is not None
        await _change(sessions, lease_expires_at=func.now())

    assert await queue.claim() is None

    source = await _source(sessions, submission.id)
    assert source.status is SourceStatus.FAILED
    assert source.error == "Ingestion stopped unexpectedly too many times"


async def test_released_source_is_queued_without_losing_an_attempt(
    sessions: Sessions, queue: JobQueue
) -> None:
    submission = await _submit(sessions)
    claim = await queue.claim()
    assert claim is not None

    await queue.release(claim)

    source = await _source(sessions, submission.id)
    assert (source.status, source.attempts) == (SourceStatus.QUEUED, 0)


async def test_new_document_content_interrupts_the_running_job(
    sessions: Sessions, queue: JobQueue
) -> None:
    await _upload(sessions, b"old")
    claim = await queue.claim()
    assert claim is not None

    assert (await _upload(sessions, b"old")).status is SourceStatus.RUNNING
    await queue.extend_lease(claim)

    assert (await _upload(sessions, b"new")).status is SourceStatus.QUEUED
    with pytest.raises(ClaimLostError):
        await queue.extend_lease(claim)
    claim = await queue.claim()
    assert claim is not None
    assert (await queue.read_document(claim))[1] == b"new"


def _rows(source_id: uuid.UUID, keys: list[str]) -> list[dict[str, Any]]:
    return [
        {
            "source_id": source_id,
            "chunk_strategy": "default",
            "chunk_key": key,
            "path": "a.py",
            "lang": "python",
            "symbol": key,
            "kind": "function",
            "start_line": 1,
            "end_line": 1,
            "text": f"text of {key}",
            "context_header": "a.py",
            "embedding": HashEmbedder().embed_query(key),
        }
        for key in keys
    ]


async def _stored(sessions: Sessions, source_id: uuid.UUID) -> tuple[object, ...]:
    """Everything a failed replacement must leave as it was, read in a new transaction."""
    async with sessions() as session:
        chunks = await session.execute(
            select(Chunk.id, Chunk.chunk_key, Chunk.text)
            .where(Chunk.source_id == source_id)
            .order_by(Chunk.id)
        )
        source = await session.get_one(Source, source_id)
        return chunks.all(), source.fingerprint, source.commit_sha, source.ingested_at


async def _replace(queue: JobQueue, claim: Claim, keys: list[str], revision: str) -> None:
    await queue.replace_chunks(
        claim,
        strategy="default",
        rows=_rows(claim.source_id, keys),
        commit_sha=revision,
        fingerprint=revision,
    )


async def _store_old_chunks(sessions: Sessions, queue: JobQueue) -> uuid.UUID:
    submission = await _submit(sessions)
    claim = await queue.claim()
    assert claim is not None
    await _replace(queue, claim, ["old1", "old2", "both"], "old")
    await _submit(sessions)
    return submission.id


async def test_failure_in_the_middle_of_insertion_keeps_the_old_chunks(
    sessions: Sessions, queue: JobQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("rankwise.ingest.queue._INSERT_BATCH", 2)
    source_id = await _store_old_chunks(sessions, queue)
    before = await _stored(sessions, source_id)
    claim = await queue.claim()
    assert claim is not None

    # The first two batches succeed, and the third repeats a key of the first.
    with pytest.raises(IntegrityError):
        await _replace(queue, claim, ["both", "new1", "new2", "new3", "new1"], "new")

    assert await _stored(sessions, source_id) == before
    assert len(before[0]) == 3  # type: ignore[arg-type]

    await _replace(queue, claim, ["both", "new1"], "new")
    after = await _stored(sessions, source_id)
    assert [row[1] for row in after[0]] == ["both", "new1"]  # type: ignore[attr-defined]
    assert after[1] == "new"


async def test_worker_that_lost_its_claim_replaces_nothing(
    sessions: Sessions, queue: JobQueue
) -> None:
    source_id = await _store_old_chunks(sessions, queue)
    before = await _stored(sessions, source_id)
    lost = await queue.claim()
    assert lost is not None
    await _change(sessions, lease_expires_at=func.now())
    current = await queue.claim()
    assert current is not None

    with pytest.raises(ClaimLostError):
        await _replace(queue, lost, ["late1", "late2"], "late")
    assert await _stored(sessions, source_id) == before

    await _replace(queue, current, ["new"], "new")
    with pytest.raises(ClaimLostError):
        await _replace(queue, lost, ["late1", "late2"], "late")
    after = await _stored(sessions, source_id)
    assert [row[1] for row in after[0]] == ["new"]  # type: ignore[attr-defined]


async def test_readers_see_the_old_or_the_new_chunks(
    sessions: Sessions, queue: JobQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("rankwise.ingest.queue._INSERT_BATCH", 1)
    source_id = await _store_old_chunks(sessions, queue)
    claim = await queue.claim()
    assert claim is not None
    new = [f"new{number}" for number in range(40)]
    replacing = asyncio.create_task(_replace(queue, claim, new, "new"))

    seen: set[tuple[object, ...]] = set()
    async with sessions() as session:
        while True:
            finished = replacing.done()
            row = await session.execute(
                select(Source.fingerprint, func.count(Chunk.id))
                .join(Chunk, isouter=True)
                .where(Source.id == source_id)
                .group_by(Source.id)
            )
            seen.add((*row.one(),))
            await session.rollback()
            if finished:
                break
    await replacing

    assert seen == {("old", 3), ("new", 40)}
