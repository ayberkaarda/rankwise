"""The job queue kept in the `source` table.

The claim protocol is that of `rankwise.jobs`. A document that is replaced while it is processed
loses its claim too, so the worker cannot store the chunks of the old content.
"""

import hashlib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Row,
    and_,
    case,
    delete,
    func,
    insert,
    literal,
    not_,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as upsert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import InstrumentedAttribute

from rankwise import telemetry
from rankwise.db.models import (
    Chunk,
    IngestStage,
    Source,
    SourceDocument,
    SourceKind,
    SourceStatus,
)
from rankwise.ingest.errors import IngestError
from rankwise.jobs import REQUEUED, JobTable

_INSERT_BATCH = 500
# Submissions take turns on this lock, so that each sees what the ones before it added.
_ADMISSION_LOCK = 0x72616E6B77697365
# The same for replacements of chunks, which have to add up what is stored.
_INDEX_LOCK = 0x72616E6B696E6478
_UNFINISHED = (SourceStatus.QUEUED, SourceStatus.RUNNING)
_FINISHED = (SourceStatus.READY, SourceStatus.FAILED)
_REQUEUED: dict[str, Any] = REQUEUED | {
    "stage": None,
    "processed": 0,
    "total": 0,
    "resubmitted": False,
}


class QueueFullError(Exception):
    """Too many sources are unfinished to accept another one."""


class UploadStorageFullError(Exception):
    """The uploaded files would take more space than allowed."""


@dataclass(frozen=True, slots=True)
class AdmissionLimits:
    max_unfinished_jobs: int
    max_stored_upload_bytes: int


@dataclass(frozen=True, slots=True)
class IndexSize:
    """What a source stores, or what all together may. Counts the bytes of texts, headers, keys."""

    chunks: int
    text_bytes: int


class IndexFullError(IngestError):
    """The index has no room for the new version of a source."""


@dataclass(frozen=True, slots=True)
class Submission:
    id: uuid.UUID
    status: SourceStatus


@dataclass(frozen=True, slots=True)
class Claim:
    source_id: uuid.UUID
    token: uuid.UUID
    kind: SourceKind
    uri: str
    name: str
    fingerprint: str | None

    @property
    def job_id(self) -> uuid.UUID:
        return self.source_id


async def submit_repository(
    session: AsyncSession,
    *,
    uri: str,
    identity: str,
    name: str,
    limits: AdmissionLimits | None = None,
) -> Submission:
    """Queue a repository, or raise `QueueFullError`.

    One that is waiting is left alone, as its run will see the latest commit. One that is running
    may have looked too early, so it runs once more afterwards, however often it is submitted.
    """
    if limits is not None:
        await _admit_job(session, SourceKind.REPO, identity, limits)
    finished = Source.status.in_(_FINISHED)
    requeued = {**_REQUEUED, "uri": uri, "name": name, "queued_at": func.now()}
    changes: dict[str, Any] = {
        column: case((finished, _typed(column, value)), else_=getattr(Source, column))
        for column, value in requeued.items()
    }
    changes["resubmitted"] = or_(Source.resubmitted, Source.status == SourceStatus.RUNNING)
    # One statement, because the worker can finish the source between two.
    row = (
        await session.execute(
            upsert(Source)
            .values(id=uuid.uuid4(), kind=SourceKind.REPO, uri=uri, identity=identity, name=name)
            .on_conflict_do_update(index_elements=["kind", "identity"], set_=changes)
            .returning(Source.id, Source.status)
        )
    ).one()
    return _submission(row)


async def submit_document(
    session: AsyncSession, *, name: str, content: bytes, limits: AdmissionLimits | None = None
) -> Submission:
    """Queue a document, or raise `QueueFullError` or `UploadStorageFullError`.

    The file name is its identity: another upload replaces the content. New content takes a running
    source away from its worker. The same content only asks for another run.
    """
    uri = f"upload:{name}"
    if limits is not None:
        await _admit_job(session, SourceKind.DOC, uri, limits)
        await _admit_bytes(session, uri, len(content), limits)
    # The no-op update locks the row, so the worker cannot finish the source in the meantime.
    row = (
        await session.execute(
            upsert(Source)
            .values(id=uuid.uuid4(), kind=SourceKind.DOC, uri=uri, identity=uri, name=name)
            .on_conflict_do_update(index_elements=["kind", "identity"], set_={"name": name})
            .returning(Source.id, Source.status)
        )
    ).one()
    sha256 = hashlib.sha256(content).hexdigest()
    stored = await session.scalar(
        select(SourceDocument.sha256).where(SourceDocument.source_id == row.id)
    )
    if stored != sha256:
        document = upsert(SourceDocument).values(source_id=row.id, sha256=sha256, content=content)
        await session.execute(
            document.on_conflict_do_update(
                index_elements=["source_id"],
                set_={"sha256": document.excluded.sha256, "content": document.excluded.content},
            )
        )
    change = update(Source).where(Source.id == row.id)
    if stored != sha256 or row.status in _FINISHED:
        change = change.values(**_REQUEUED, queued_at=func.now())
    else:
        change = change.values(resubmitted=Source.status == SourceStatus.RUNNING)
    row = (await session.execute(change.returning(Source.id, Source.status))).one()
    return _submission(row)


async def _admit_job(
    session: AsyncSession, kind: SourceKind, identity: str, limits: AdmissionLimits
) -> None:
    """Make sure that there is a place in the queue. Holds the lock until the transaction ends."""
    await session.execute(select(func.pg_advisory_xact_lock(_ADMISSION_LOCK)))
    unfinished = Source.status.in_(_UNFINISHED)
    has_place = await session.scalar(
        select(unfinished).where(Source.kind == kind, Source.identity == identity)
    )
    if not has_place:
        count = await session.scalar(select(func.count()).select_from(Source).where(unfinished))
        if (count or 0) >= limits.max_unfinished_jobs:
            raise QueueFullError


async def _admit_bytes(
    session: AsyncSession, identity: str, size: int, limits: AdmissionLimits
) -> None:
    """Make sure that the file fits. The file that it replaces does not count."""
    others = await session.scalar(
        select(func.coalesce(func.sum(func.octet_length(SourceDocument.content)), 0))
        .join(Source, Source.id == SourceDocument.source_id)
        .where(Source.identity != identity)
    )
    if (others or 0) + size > limits.max_stored_upload_bytes:
        raise UploadStorageFullError


def _typed(column: str, value: Any) -> Any:
    """A literal that has the type of the column, which a plain value inside CASE lacks."""
    if isinstance(value, ColumnElement | InstrumentedAttribute):
        return value
    return literal(value, Source.__table__.c[column].type)


def _end_of_run(
    status: SourceStatus, *, chunk_count: int = 0, error: str | None = None
) -> dict[str, Any]:
    """The values that end a run, or queue the next one if it was asked for meanwhile."""
    outcome = {
        "status": status,
        "processed": chunk_count,
        "total": chunk_count,
        "error": error,
        "attempts": Source.attempts,
        "queued_at": Source.queued_at,
    }
    following = {**_REQUEUED, "queued_at": func.now()}
    values: dict[str, Any] = {
        column: case(
            (Source.resubmitted, _typed(column, following[column])), else_=_typed(column, value)
        )
        for column, value in outcome.items()
    }
    return values | {
        "stage": None,
        "claim_token": None,
        "lease_expires_at": None,
        "resubmitted": False,
    }


async def _drop_failed_uploads(session: AsyncSession, source_ids: Sequence[uuid.UUID]) -> None:
    """Free the space of files that failed. Submitting one again sends the file again."""
    failed = select(Source.id).where(
        Source.id.in_(source_ids), Source.status == SourceStatus.FAILED
    )
    await session.execute(delete(SourceDocument).where(SourceDocument.source_id.in_(failed)))


def _size_of(rows: Sequence[dict[str, Any]]) -> IndexSize:
    columns = ("text", "context_header", "chunk_key")
    return IndexSize(
        chunks=len(rows),
        text_bytes=sum(len(row[column].encode()) for row in rows for column in columns),
    )


async def _check_budget(
    session: AsyncSession,
    claim: Claim,
    strategy: str,
    size: IndexSize,
    budget: IndexSize,
) -> None:
    """Compare the index after the replacement with the budget.

    What is replaced does not count. A source may always become smaller, also in an index that is
    over a budget that was lowered.
    """
    stored_bytes = (
        func.octet_length(Chunk.text)
        + func.octet_length(Chunk.context_header)
        + func.octet_length(Chunk.chunk_key)
    )
    replaced = and_(Chunk.source_id == claim.source_id, Chunk.chunk_strategy == strategy)
    old_chunks, old_bytes, other_chunks, other_bytes = (
        await session.execute(
            select(
                func.count().filter(replaced),
                func.coalesce(func.sum(stored_bytes).filter(replaced), 0),
                func.count().filter(not_(replaced)),
                func.coalesce(func.sum(stored_bytes).filter(not_(replaced)), 0),
            ).select_from(Chunk)
        )
    ).one()
    for unit, old, new, others, limit in (
        ("chunks", old_chunks, size.chunks, other_chunks, budget.chunks),
        ("bytes of text", old_bytes, size.text_bytes, other_bytes, budget.text_bytes),
    ):
        if others + new > limit and new > old:
            kept = " What was indexed of this source before stays searchable." if old_chunks else ""
            raise IndexFullError(
                f"The index is full: with this source it would have {others + new} {unit}, and "
                f"{limit} are allowed.{kept}"
            )


def _submission(row: Row[uuid.UUID, SourceStatus]) -> Submission:
    return Submission(id=row[0], status=row[1])


class JobQueue:
    """The worker's side of the queue. Every method runs in a transaction of its own."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        lease_seconds: float,
        max_attempts: int,
    ) -> None:
        self._session_factory = session_factory
        self._table = JobTable(Source, lease_seconds, max_attempts)

    async def claim(self) -> Claim | None:
        """Take the oldest waiting source, or one whose worker disappeared."""
        token = uuid.uuid4()
        async with self._session_factory.begin() as session:
            given_up = await self._table.give_up(
                session,
                _end_of_run(
                    SourceStatus.FAILED, error="Ingestion stopped unexpectedly too many times"
                ),
            )
            await _drop_failed_uploads(session, given_up)
            row = await self._table.claim(
                session,
                token,
                (Source.id, Source.kind, Source.uri, Source.name, Source.fingerprint),
                stage=IngestStage.FETCH,
                processed=0,
                total=0,
                # This run sees everything submitted before it.
                resubmitted=False,
            )
        telemetry.count_expired_leases(
            "ingestion", retried=row is not None and row.was_abandoned, given_up=len(given_up)
        )
        if row is None:
            return None
        return Claim(row.id, token, row.kind, row.uri, row.name, row.fingerprint)

    async def extend_lease(self, claim: Claim) -> None:
        async with self._session_factory.begin() as session:
            await self._table.extend_lease(session, claim)

    async def report_progress(
        self, claim: Claim, stage: IngestStage, processed: int, total: int
    ) -> None:
        async with self._session_factory.begin() as session:
            await self._table.update(session, claim, stage=stage, processed=processed, total=total)

    async def read_document(self, claim: Claim) -> tuple[str, bytes]:
        """Return the hash and the content of the uploaded file."""
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    select(SourceDocument.sha256, SourceDocument.content).where(
                        SourceDocument.source_id == claim.source_id
                    )
                )
            ).one()
        return row.sha256, row.content

    async def confirm(self, claim: Claim) -> None:
        """Finish a source whose stored chunks are still current."""
        async with self._session_factory.begin() as session:
            stored = await session.scalar(
                select(func.count()).where(Chunk.source_id == claim.source_id)
            )
            await self._finish(session, claim, stored or 0)

    async def check_room(
        self, claim: Claim, *, strategy: str, size: IndexSize, budget: IndexSize
    ) -> None:
        """Raise `IndexFullError` if a replacement of this size would not fit now.

        Saves work that would be refused in the end. Only `replace_chunks` decides.
        """
        async with self._session_factory() as session:
            await _check_budget(session, claim, strategy, size, budget)

    async def replace_chunks(
        self,
        claim: Claim,
        *,
        strategy: str,
        rows: Sequence[dict[str, Any]],
        commit_sha: str | None,
        fingerprint: str | None,
        warning: str | None = None,
        budget: IndexSize | None = None,
    ) -> None:
        """Swap the source's chunks in one transaction, so readers see the old or the new set.

        Without a fingerprint, the next submission processes the same revision again. Raises
        `IndexFullError` and changes nothing if the index would exceed the budget.
        """
        async with self._session_factory.begin() as session:
            if budget is not None:
                # Other replacements wait until this one is stored, and then count it.
                await session.execute(select(func.pg_advisory_xact_lock(_INDEX_LOCK)))
                await _check_budget(session, claim, strategy, _size_of(rows), budget)
            await session.execute(
                delete(Chunk).where(
                    Chunk.source_id == claim.source_id, Chunk.chunk_strategy == strategy
                )
            )
            for start in range(0, len(rows), _INSERT_BATCH):
                await session.execute(insert(Chunk), rows[start : start + _INSERT_BATCH])
            # Last, because it locks the row: until here the lease can still be extended. It also
            # undoes everything above when the claim is gone.
            await self._finish(
                session,
                claim,
                len(rows),
                commit_sha=commit_sha,
                error=warning,
                fingerprint=fingerprint,
                ingested_at=func.now(),
            )

    async def fail(self, claim: Claim, message: str) -> None:
        """Give up on a source. What was stored by earlier runs stays."""
        async with self._session_factory.begin() as session:
            await self._table.update(
                session, claim, **_end_of_run(SourceStatus.FAILED, error=message)
            )
            await _drop_failed_uploads(session, [claim.source_id])

    async def release(self, claim: Claim) -> None:
        """Give an unfinished source back when the worker shuts down."""
        async with self._session_factory.begin() as session:
            await self._table.release(session, claim, **_REQUEUED)

    async def _finish(
        self,
        session: AsyncSession,
        claim: Claim,
        chunk_count: int,
        error: str | None = None,
        **values: Any,
    ) -> None:
        end = _end_of_run(SourceStatus.READY, chunk_count=chunk_count, error=error)
        await self._table.update(session, claim, **end, **values)
