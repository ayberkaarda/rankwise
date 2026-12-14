"""The job queue kept in the `source` table.

A worker claims a source by writing a fresh token and a lease into its row. Every later write names
the token, so a worker that lost its lease, or whose document was replaced, cannot overwrite newer
work.
"""

import hashlib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import Row, and_, case, delete, func, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as upsert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from rankwise.db.models import (
    Chunk,
    IngestStage,
    Source,
    SourceDocument,
    SourceKind,
    SourceStatus,
)

_INSERT_BATCH = 500
_REQUEUED: dict[str, Any] = {
    "status": SourceStatus.QUEUED,
    "stage": None,
    "processed": 0,
    "total": 0,
    "error": None,
    "attempts": 0,
    "claim_token": None,
    "lease_expires_at": None,
}
_FINISHED = (SourceStatus.READY, SourceStatus.FAILED)


class ClaimLostError(Exception):
    """Another worker or a newer submission took the source over."""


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


async def submit_repository(
    session: AsyncSession, *, uri: str, identity: str, name: str
) -> Submission:
    """Queue a repository. One that is already waiting or running is left alone."""
    row = (
        await session.execute(
            upsert(Source)
            .values(id=uuid.uuid4(), kind=SourceKind.REPO, uri=uri, identity=identity, name=name)
            .on_conflict_do_update(
                index_elements=["kind", "identity"],
                set_={**_REQUEUED, "uri": uri, "name": name, "queued_at": func.now()},
                where=Source.status.in_(_FINISHED),
            )
            .returning(Source.id, Source.status)
        )
    ).one_or_none()
    if row is None:
        row = (
            await session.execute(
                select(Source.id, Source.status).where(
                    Source.kind == SourceKind.REPO, Source.identity == identity
                )
            )
        ).one()
    return _submission(row)


async def submit_document(session: AsyncSession, *, name: str, content: bytes) -> Submission:
    """Queue a document. The file name is its identity: another upload replaces the content.

    New content takes a running source away from its worker. The same content does not.
    """
    uri = f"upload:{name}"
    # The no-op update locks the row, so that concurrent uploads of one name take turns.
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
    if stored != sha256 or row.status in _FINISHED:
        row = (
            await session.execute(
                update(Source)
                .where(Source.id == row.id)
                .values(**_REQUEUED, queued_at=func.now())
                .returning(Source.id, Source.status)
            )
        ).one()
    return _submission(row)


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
        self._lease = timedelta(seconds=lease_seconds)
        self._max_attempts = max_attempts

    async def claim(self) -> Claim | None:
        """Take the oldest waiting source, or one whose worker disappeared."""
        abandoned = and_(
            Source.status == SourceStatus.RUNNING,
            or_(Source.lease_expires_at.is_(None), Source.lease_expires_at < func.now()),
        )
        async with self._session_factory.begin() as session:
            # A source that keeps killing its worker must not be retried for ever.
            await session.execute(
                update(Source)
                .where(abandoned, Source.attempts >= self._max_attempts)
                .values(
                    status=SourceStatus.FAILED,
                    stage=None,
                    error="Ingestion stopped unexpectedly too many times",
                    claim_token=None,
                    lease_expires_at=None,
                )
            )
            following = (
                select(Source.id)
                .where(
                    or_(
                        Source.status == SourceStatus.QUEUED,
                        and_(abandoned, Source.attempts < self._max_attempts),
                    )
                )
                .order_by(Source.queued_at, Source.id)
                .limit(1)
                .with_for_update(skip_locked=True)
                .cte("following")
            )
            token = uuid.uuid4()
            row = (
                await session.execute(
                    update(Source)
                    .where(Source.id == following.c.id)
                    .values(
                        status=SourceStatus.RUNNING,
                        stage=IngestStage.FETCH,
                        processed=0,
                        total=0,
                        error=None,
                        attempts=Source.attempts + 1,
                        claim_token=token,
                        lease_expires_at=func.now() + self._lease,
                    )
                    .returning(Source.id, Source.kind, Source.uri, Source.name, Source.fingerprint)
                )
            ).one_or_none()
        if row is None:
            return None
        return Claim(row.id, token, row.kind, row.uri, row.name, row.fingerprint)

    async def extend_lease(self, claim: Claim) -> None:
        async with self._session_factory.begin() as session:
            await self._update(session, claim, lease_expires_at=func.now() + self._lease)

    async def report_progress(
        self, claim: Claim, stage: IngestStage, processed: int, total: int
    ) -> None:
        async with self._session_factory.begin() as session:
            await self._update(session, claim, stage=stage, processed=processed, total=total)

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

    async def replace_chunks(
        self,
        claim: Claim,
        *,
        strategy: str,
        rows: Sequence[dict[str, Any]],
        commit_sha: str | None,
        fingerprint: str,
    ) -> None:
        """Swap the source's chunks in one transaction, so readers see the old or the new set."""
        async with self._session_factory.begin() as session:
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
                fingerprint=fingerprint,
                ingested_at=func.now(),
            )

    async def fail(self, claim: Claim, message: str) -> None:
        async with self._session_factory.begin() as session:
            await self._update(
                session,
                claim,
                status=SourceStatus.FAILED,
                stage=None,
                error=message,
                claim_token=None,
                lease_expires_at=None,
            )

    async def release(self, claim: Claim) -> None:
        """Give an unfinished source back when the worker shuts down."""
        attempts = case((Source.attempts > 0, Source.attempts - 1), else_=0)
        async with self._session_factory.begin() as session:
            await self._update(session, claim, **(_REQUEUED | {"attempts": attempts}))

    async def _finish(
        self, session: AsyncSession, claim: Claim, chunk_count: int, **values: Any
    ) -> None:
        await self._update(
            session,
            claim,
            status=SourceStatus.READY,
            stage=None,
            processed=chunk_count,
            total=chunk_count,
            error=None,
            claim_token=None,
            lease_expires_at=None,
            **values,
        )

    async def _update(self, session: AsyncSession, claim: Claim, **values: Any) -> None:
        updated = await session.scalar(
            update(Source)
            .where(Source.id == claim.source_id, Source.claim_token == claim.token)
            .values(**values)
            .returning(Source.id)
        )
        if updated is None:
            raise ClaimLostError(str(claim.source_id))
