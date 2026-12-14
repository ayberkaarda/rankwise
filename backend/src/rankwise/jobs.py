"""Jobs that are rows of a table: how a worker claims, keeps and finishes one.

A worker claims a row by writing a fresh token and a lease into it. Every later write names the
token, so a worker that lost its lease cannot overwrite newer work. When a worker dies, its lease
runs out and the row can be claimed again, until it has used up its attempts.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import Callable, Coroutine, Sequence
from contextlib import AbstractContextManager, suppress
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from sqlalchemy import ColumnElement, Row, and_, case, func, or_, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from rankwise.db.models import Experiment, Source
from rankwise.errors import JobError
from rankwise.telemetry import JobRun

logger = logging.getLogger(__name__)

_QUEUED = "queued"
_RUNNING = "running"
# The columns that every job table has, as they are for a job that waits for its first attempt.
REQUEUED: dict[str, Any] = {
    "status": _QUEUED,
    "error": None,
    "attempts": 0,
    "claim_token": None,
    "lease_expires_at": None,
}


class ClaimLostError(Exception):
    """Another worker or a newer submission took the job over."""


class Claim(Protocol):
    @property
    def job_id(self) -> uuid.UUID: ...
    @property
    def token(self) -> uuid.UUID: ...


class JobTable:
    """The statements of the claim protocol. The caller provides the transactions."""

    def __init__(
        self, model: type[Source] | type[Experiment], lease_seconds: float, max_attempts: int
    ) -> None:
        self._model = model
        self._lease = timedelta(seconds=lease_seconds)
        self.max_attempts = max_attempts

    @property
    def _abandoned(self) -> ColumnElement[bool]:
        model = self._model
        return and_(
            model.status == _RUNNING,
            or_(model.lease_expires_at.is_(None), model.lease_expires_at < func.now()),
        )

    async def give_up(self, session: AsyncSession, values: dict[str, Any]) -> Sequence[uuid.UUID]:
        """End the jobs that keep losing their worker, so that they are not retried for ever."""
        ended = await session.scalars(
            update(self._model)
            .where(self._abandoned, self._model.attempts >= self.max_attempts)
            .values(values)
            .returning(self._model.id)
        )
        return ended.all()

    async def claim(
        self,
        session: AsyncSession,
        token: uuid.UUID,
        returning: Sequence[InstrumentedAttribute[Any]],
        *,
        eligible: ColumnElement[bool] | None = None,
        **values: Any,
    ) -> Row[Any] | None:
        """Take the oldest waiting job, or one whose worker disappeared.

        Besides the columns asked for, the row says in `was_abandoned` which of the two it is.
        """
        model = self._model
        following = (
            select(model.id, (model.status == _RUNNING).label("was_abandoned"))
            .where(
                or_(
                    model.status == _QUEUED,
                    and_(self._abandoned, model.attempts < self.max_attempts),
                ),
                true() if eligible is None else eligible,
            )
            .order_by(model.queued_at, model.id)
            .limit(1)
            .with_for_update(skip_locked=True)
            .cte("following")
        )
        values = {
            "status": _RUNNING,
            "error": None,
            "attempts": model.attempts + 1,
            "claim_token": token,
            "lease_expires_at": func.now() + self._lease,
            **values,
        }
        return (
            await session.execute(
                update(model)
                .where(model.id == following.c.id)
                .values(values)
                .returning(*returning, following.c.was_abandoned)
            )
        ).one_or_none()

    async def update(self, session: AsyncSession, claim: Claim, **values: Any) -> None:
        """Change a claimed job, or raise ClaimLostError, which undoes the transaction."""
        updated = await session.scalar(
            update(self._model)
            .where(self._model.id == claim.job_id, self._model.claim_token == claim.token)
            .values(values)
            .returning(self._model.id)
        )
        if updated is None:
            raise ClaimLostError(str(claim.job_id))

    async def extend_lease(self, session: AsyncSession, claim: Claim) -> None:
        await self.update(session, claim, lease_expires_at=func.now() + self._lease)

    async def release(self, session: AsyncSession, claim: Claim, **values: Any) -> None:
        """Give an unfinished job back. The attempt does not count."""
        attempts = case((self._model.attempts > 0, self._model.attempts - 1), else_=0)
        await self.update(session, claim, **(REQUEUED | values | {"attempts": attempts}))


class Queue[C: Claim](Protocol):
    """What `run_job` needs. Every method runs in a transaction of its own."""

    async def extend_lease(self, claim: C) -> None: ...
    async def fail(self, claim: C, message: str) -> None: ...
    async def release(self, claim: C) -> None: ...


@dataclass(frozen=True, slots=True)
class JobLimits:
    lease_seconds: float
    timeout_seconds: float


async def run_job[C: Claim](
    queue: Queue[C],
    claim: C,
    work: Callable[[C], Coroutine[Any, Any, str]],
    *,
    activity: str,
    observation: AbstractContextManager[JobRun],
    limits: JobLimits,
) -> None:
    """Do the work and record a failure. `work` itself records its success, and returns its outcome.

    Raises only if the database is unreachable or the task is cancelled. `activity` starts the
    messages for the user, for example `Ingestion`. The log names jobs by their id only.
    """
    started = time.monotonic()
    heartbeat = asyncio.create_task(_keep_lease(queue, claim, limits.lease_seconds))
    with observation as run:
        try:
            failure = await _attempt(claim, work, run, activity, limits.timeout_seconds)
            if failure is None:
                seconds = time.monotonic() - started
                logger.info("%s %s ended after %.1f s", activity, claim.job_id, seconds)
            else:
                await queue.fail(claim, failure)
        except ClaimLostError:
            run.outcome = "superseded"
            logger.info("%s %s was taken over, its result is dropped", activity, claim.job_id)
        except asyncio.CancelledError:
            run.outcome = "interrupted"
            with suppress(ClaimLostError):
                await queue.release(claim)
            raise
        finally:
            heartbeat.cancel()


async def _attempt[C: Claim](
    claim: C,
    work: Callable[[C], Coroutine[Any, Any, str]],
    run: JobRun,
    activity: str,
    timeout_seconds: float,
) -> str | None:
    """Return None on success, or the message for the user."""
    outcome = "failed"
    try:
        async with asyncio.timeout(timeout_seconds):
            outcome = await work(claim)
    except ClaimLostError:
        raise
    except JobError as error:
        reason = str(error) if error.loggable else "its `error` says why"
        logger.warning("%s %s failed: %s", activity, claim.job_id, reason)
        return str(error)
    except TimeoutError:
        outcome = "timeout"
        logger.warning("%s %s exceeded the time limit", activity, claim.job_id)
        return f"{activity} took too long"
    except Exception:
        logger.exception("%s %s failed", activity, claim.job_id)
        return f"{activity} failed because of an internal error"
    else:
        return None
    finally:
        run.outcome = outcome


async def _keep_lease[C: Claim](queue: Queue[C], claim: C, lease_seconds: float) -> None:
    while True:
        await asyncio.sleep(lease_seconds / 3)
        try:
            await queue.extend_lease(claim)
        except ClaimLostError:
            return
        except Exception:
            logger.warning("could not extend the lease of %s", claim.job_id, exc_info=True)
