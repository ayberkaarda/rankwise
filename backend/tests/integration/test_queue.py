import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from rankwise.db.models import IngestStage, Source, SourceStatus
from rankwise.db.session import create_engine, create_session_factory
from rankwise.ingest.queue import (
    ClaimLostError,
    JobQueue,
    Submission,
    submit_document,
    submit_repository,
)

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
