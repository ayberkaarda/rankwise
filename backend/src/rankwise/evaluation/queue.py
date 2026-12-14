"""The job queue kept in the `experiment` table, and the results it ends with.

The claim protocol is that of `rankwise.jobs`. Nothing is stored before a run is complete, and then
everything in one transaction, so an experiment never mixes the results of two attempts.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from rankwise import telemetry
from rankwise.db.models import (
    EvalQuery,
    EvalSet,
    Experiment,
    ExperimentComparison,
    ExperimentQueryResult,
    ExperimentResult,
    ExperimentStatus,
    Metric,
    Source,
    SourceStatus,
)
from rankwise.errors import JobError
from rankwise.evaluation.aggregate import ExperimentAggregate, QueryMeasurement
from rankwise.evaluation.variants import Variant
from rankwise.ingest.queue import QueueFullError
from rankwise.jobs import JobTable

# Submissions take turns on this lock, so that each sees what the ones before it added.
_ADMISSION_LOCK = 0x72616E6B65787072
_UNFINISHED = (ExperimentStatus.QUEUED, ExperimentStatus.RUNNING)
_SOURCE_UNFINISHED = (SourceStatus.QUEUED, SourceStatus.RUNNING)
_INTERRUPTED = "The experiment was interrupted too many times"


class ExperimentError(JobError):
    """An expected failure of an experiment. The message names sources, queries and variants."""


class EvalSetNotFoundError(LookupError):
    pass


class EvalSetSupersededError(Exception):
    """A newer version of the evaluation set has been loaded."""


@dataclass(frozen=True, slots=True)
class ExperimentClaim:
    job_id: uuid.UUID
    token: uuid.UUID
    name: str
    # There will be no other, so this one must not be given up for an ingestion.
    last_attempt: bool


@dataclass(frozen=True, slots=True)
class SourceState:
    """The stored content of the source as a run found it, whatever its latest ingestion is doing.

    The fingerprint identifies the content, and `ingested_at` changes whenever the chunks do.
    """

    id: uuid.UUID
    name: str
    uri: str
    commit_sha: str | None
    fingerprint: str
    ingested_at: datetime | None


@dataclass(frozen=True, slots=True)
class PlannedQuery:
    id: uuid.UUID
    key: str
    text: str
    category: str
    relevant: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Plan:
    """Everything that a run needs to know."""

    eval_set_id: uuid.UUID
    eval_set_sha256: str
    source: SourceState
    queries: tuple[PlannedQuery, ...]
    variants: tuple[Variant, ...]


@dataclass(frozen=True, slots=True)
class QueryResult:
    variant_label: str
    query: PlannedQuery
    measurement: QueryMeasurement
    first_relevant_rank: int | None


async def lock_admission(session: AsyncSession) -> None:
    await session.execute(select(func.pg_advisory_xact_lock(_ADMISSION_LOCK)))


async def submit_experiment(
    session: AsyncSession,
    *,
    name: str,
    eval_set_id: uuid.UUID,
    variants: Sequence[Variant],
    max_unfinished: int | None = None,
) -> uuid.UUID:
    """Queue an experiment.

    Raises `QueueFullError`, `EvalSetNotFoundError` or `EvalSetSupersededError`.
    """
    await lock_admission(session)
    superseded = await session.scalar(select(EvalSet.superseded).where(EvalSet.id == eval_set_id))
    if superseded is None:
        raise EvalSetNotFoundError(str(eval_set_id))
    if superseded:
        raise EvalSetSupersededError(str(eval_set_id))
    if max_unfinished is not None:
        unfinished = await session.scalar(
            select(func.count()).select_from(Experiment).where(Experiment.status.in_(_UNFINISHED))
        )
        if (unfinished or 0) >= max_unfinished:
            raise QueueFullError
    experiment_id = uuid.uuid4()
    await session.execute(
        insert(Experiment).values(
            id=experiment_id,
            name=name,
            eval_set_id=eval_set_id,
            config={"variants": [variant.model_dump(mode="json") for variant in variants]},
        )
    )
    return experiment_id


class ExperimentQueue:
    """The worker's side of the queue. Every method runs in a transaction of its own."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        lease_seconds: float,
        max_attempts: int,
    ) -> None:
        self._session_factory = session_factory
        self._table = JobTable(Experiment, lease_seconds, max_attempts)

    async def claim(self) -> ExperimentClaim | None:
        """Take the oldest experiment whose source is not waiting for an ingestion.

        Its chunks could be searched, but the ingestion may be about to replace them.
        """
        token = uuid.uuid4()
        source_is_settled = Experiment.eval_set_id.in_(
            select(EvalSet.id)
            .join(Source, Source.id == EvalSet.source_id)
            .where(Source.status.not_in(_SOURCE_UNFINISHED))
        )
        async with self._session_factory.begin() as session:
            given_up = await self._table.give_up(session, _failure(_INTERRUPTED))
            row = await self._table.claim(
                session,
                token,
                (Experiment.id, Experiment.name, Experiment.attempts),
                eligible=source_is_settled,
                progress_done=0,
                progress_total=0,
            )
        telemetry.count_expired_leases(
            "experiment", retried=row is not None and row.was_abandoned, given_up=len(given_up)
        )
        if row is None:
            return None
        last_attempt = row.attempts >= self._table.max_attempts
        return ExperimentClaim(row.id, token, row.name, last_attempt)

    async def start(self, claim: ExperimentClaim) -> Plan:
        """Read what has to be measured, and pin the content of the source.

        Every attempt of an experiment must find the content that the first one found.
        """
        async with self._session_factory.begin() as session:
            row = (
                await session.execute(
                    select(
                        Experiment.config,
                        Experiment.source_fingerprint.label("pinned"),
                        EvalSet.id.label("eval_set_id"),
                        EvalSet.sha256,
                        Source,
                    )
                    .join(EvalSet, EvalSet.id == Experiment.eval_set_id)
                    .join(Source, Source.id == EvalSet.source_id)
                    .where(Experiment.id == claim.job_id)
                )
            ).one()
            state = _source_state(row.Source, row.pinned)
            await self._table.update(session, claim, source_fingerprint=state.fingerprint)
            queries = await session.scalars(
                select(EvalQuery)
                .where(EvalQuery.eval_set_id == row.eval_set_id)
                .order_by(EvalQuery.position)
            )
            return Plan(
                eval_set_id=row.eval_set_id,
                eval_set_sha256=row.sha256,
                source=state,
                queries=tuple(
                    PlannedQuery(q.id, q.key, q.query, q.category, tuple(q.relevant_chunk_keys))
                    for q in queries
                ),
                variants=tuple(map(Variant.model_validate, row.config["variants"])),
            )

    async def check_source(self, source: SourceState) -> None:
        """Make sure that all searches since `start` saw the same chunks."""
        async with self._session_factory() as session:
            await _check_source(session, source)

    async def report_progress(self, claim: ExperimentClaim, done: int, total: int) -> None:
        async with self._session_factory.begin() as session:
            await self._table.update(session, claim, progress_done=done, progress_total=total)

    async def finish(
        self,
        claim: ExperimentClaim,
        plan: Plan,
        results: Iterable[QueryResult],
        summary: ExperimentAggregate,
        provenance: dict[str, Any],
    ) -> None:
        """Store all results at once, provided that the claim and the source are still the same."""
        async with self._session_factory.begin() as session:
            # First, so that a worker that lost its claim stops here. It also locks the row.
            await self._table.update(
                session,
                claim,
                status=ExperimentStatus.DONE,
                provenance=provenance,
                claim_token=None,
                lease_expires_at=None,
            )
            # Locks the source, so that its chunks cannot be replaced before the results are in.
            await _check_source(session, plan.source, lock=True)
            await session.execute(
                insert(ExperimentQueryResult),
                [_query_row(claim.job_id, plan.eval_set_id, result) for result in results],
            )
            await session.execute(insert(ExperimentResult), _result_rows(claim.job_id, summary))
            if comparisons := _comparison_rows(claim.job_id, summary):
                await session.execute(insert(ExperimentComparison), comparisons)

    async def extend_lease(self, claim: ExperimentClaim) -> None:
        async with self._session_factory.begin() as session:
            await self._table.extend_lease(session, claim)

    async def fail(self, claim: ExperimentClaim, message: str) -> None:
        async with self._session_factory.begin() as session:
            await self._table.update(session, claim, **_failure(message))

    async def release(self, claim: ExperimentClaim) -> None:
        """Give an unfinished experiment back when the worker shuts down."""
        async with self._session_factory.begin() as session:
            await self._table.release(session, claim, progress_done=0, progress_total=0)

    async def ingestion_is_waiting(self) -> bool:
        async with self._session_factory() as session:
            waiting = select(Source.id).where(Source.status == SourceStatus.QUEUED).exists()
            return bool(await session.scalar(select(waiting)))

    async def step_aside(self, claim: ExperimentClaim) -> None:
        """Wait in the queue again. This counts as an attempt, so that it cannot go on for ever."""
        async with self._session_factory.begin() as session:
            await self._table.update(
                session,
                claim,
                status=ExperimentStatus.QUEUED,
                progress_done=0,
                progress_total=0,
                claim_token=None,
                lease_expires_at=None,
            )


def _failure(message: str) -> dict[str, Any]:
    return {
        "status": ExperimentStatus.FAILED,
        "error": message,
        "claim_token": None,
        "lease_expires_at": None,
    }


def _source_state(source: Source, pinned: str | None) -> SourceState:
    if source.fingerprint is None:
        raise ExperimentError(
            f"The source {source.name!r} is not completely ingested. "
            "Submit it again before measuring"
        )
    if pinned is not None and pinned != source.fingerprint:
        raise ExperimentError(_changed(source.name))
    return SourceState(
        id=source.id,
        name=source.name,
        uri=source.uri,
        commit_sha=source.commit_sha,
        fingerprint=source.fingerprint,
        ingested_at=source.ingested_at,
    )


async def _check_source(session: AsyncSession, source: SourceState, *, lock: bool = False) -> None:
    statement = select(Source.fingerprint, Source.ingested_at).where(Source.id == source.id)
    row = (await session.execute(statement.with_for_update(read=True) if lock else statement)).one()
    if (row.fingerprint, row.ingested_at) != (source.fingerprint, source.ingested_at):
        raise ExperimentError(_changed(source.name))


def _changed(source_name: str) -> str:
    return (
        f"The source {source_name!r} was ingested with other content while the experiment was "
        "running. Start a new experiment"
    )


def _query_row(
    experiment_id: uuid.UUID, eval_set_id: uuid.UUID, result: QueryResult
) -> dict[str, Any]:
    measurement = result.measurement
    return {
        "experiment_id": experiment_id,
        "variant_label": result.variant_label,
        "eval_query_id": result.query.id,
        "eval_set_id": eval_set_id,
        "recall_at_5": measurement.recall_at_5,
        "recall_at_10": measurement.recall_at_10,
        "mrr_at_10": measurement.mrr_at_10,
        "ndcg_at_10": measurement.ndcg_at_10,
        "first_relevant_rank": result.first_relevant_rank,
        "latencies_ms": list(measurement.latencies_ms),
    }


def _result_rows(experiment_id: uuid.UUID, summary: ExperimentAggregate) -> list[dict[str, Any]]:
    return [
        {
            "experiment_id": experiment_id,
            "variant_label": variant.label,
            "metric": metric,
            "k": k,
            "value": value,
        }
        for variant in summary.variants
        for metric, k, value in (
            (Metric.RECALL, 5, variant.metrics["recall@5"]),
            (Metric.RECALL, 10, variant.metrics["recall@10"]),
            (Metric.MRR, 10, variant.metrics["mrr@10"]),
            (Metric.NDCG, 10, variant.metrics["ndcg@10"]),
            (Metric.LATENCY_P50_MS, None, variant.latency_ms["p50"]),
            (Metric.LATENCY_P95_MS, None, variant.latency_ms["p95"]),
        )
    ]


def _comparison_rows(
    experiment_id: uuid.UUID, summary: ExperimentAggregate
) -> list[dict[str, Any]]:
    return [
        {
            "experiment_id": experiment_id,
            "variant_label": variant.label,
            "baseline_label": variant.comparison["baseline"],
            "delta": variant.comparison["delta"],
            "ci_low": variant.comparison["ci_low"],
            "ci_high": variant.comparison["ci_high"],
        }
        for variant in summary.variants
        if variant.comparison is not None
    ]
