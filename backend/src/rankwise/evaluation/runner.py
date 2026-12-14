"""Run a claimed experiment: one pass for quality, then several for latency.

All searches run one after another, so that variants never compete for the processor. Within a pass,
each query goes through all variants before the next one, in the balanced order of `schedule`. A
disturbance of the machine therefore hits all variants alike, and so does the benefit of warm
caches.

A source that waits for its ingestion goes first. The run then drops what it has and starts over, so
that no experiment mixes latencies from before and after the index grew.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from rankwise import telemetry
from rankwise.config import Settings
from rankwise.db.models import Chunk
from rankwise.embedding import Embedder
from rankwise.evaluation.aggregate import QueryMeasurement, VariantMeasurements, aggregate
from rankwise.evaluation.metrics import (
    first_relevant_rank,
    ndcg_at_k,
    recall_at_k,
    reciprocal_rank_at_k,
)
from rankwise.evaluation.provenance import describe_run
from rankwise.evaluation.queue import (
    ExperimentClaim,
    ExperimentError,
    ExperimentQueue,
    Plan,
    PlannedQuery,
    QueryResult,
)
from rankwise.evaluation.schedule import variant_order
from rankwise.evaluation.variants import RESULTS, Variant
from rankwise.ingest.pipeline import fingerprint
from rankwise.jobs import JobLimits, run_job
from rankwise.search.models import SearchResponse
from rankwise.search.service import SearchTimeoutError, search

logger = logging.getLogger(__name__)

# With the 53 queries of the demo set, the 95th percentile rests on 265 values per variant.
TIMING_PASSES = 5
_REPORT_SECONDS = 1.0
_MAX_LISTED_KEYS = 20


class _IngestionWaitingError(Exception):
    """A source was submitted while the experiment was running."""


class ExperimentRunner:
    def __init__(
        self,
        settings: Settings,
        engine: AsyncEngine,
        queue: ExperimentQueue,
        embedder: Embedder,
    ) -> None:
        self._settings = settings
        self._engine = engine
        self._queue = queue
        self._embedder = embedder

    async def run(self, claim: ExperimentClaim) -> None:
        """Run an experiment and record the outcome. Raises only if the database is unreachable."""
        await run_job(
            self._queue,
            claim,
            self._measure_or_step_aside,
            activity="The experiment",
            observation=telemetry.observe_experiment(claim.job_id),
            limits=JobLimits(
                self._settings.worker_lease_seconds, self._settings.job_timeout_seconds
            ),
        )

    async def _measure_or_step_aside(self, claim: ExperimentClaim) -> str:
        """Return how it ended, for the metrics."""
        try:
            await self._measure(claim)
        except _IngestionWaitingError:
            logger.info("experiment %s steps aside for an ingestion", claim.job_id)
            await self._queue.step_aside(claim)
            return "stepped_aside"
        return "done"

    async def _measure(self, claim: ExperimentClaim) -> None:
        plan = await self._queue.start(claim)
        self._check_index(plan)
        await self._check_relevant_keys(plan)
        async with self._engine.begin() as connection:
            # A run often starts seconds after the ingestion. Statistics that arrive in the middle
            # could change the query plans, and with them latency and approximate results.
            # The function has the rights for it, which the worker itself has not.
            await connection.execute(text("SELECT analyze_chunk()"))
        progress = _Progress(self._queue, claim, plan)

        # It warms the caches up too, so its latencies are not used. The responses hold the text of
        # all results, so only their scores are kept.
        with telemetry.observe_experiment_pass("quality", _IngestionWaitingError):
            scores = {
                (variant.label, query.key): _score(query, await self._search(plan, variant, query))
                async for variant, query in progress.searches(0)
            }
        await self._queue.check_source(plan.source)
        latencies: dict[tuple[str, str], list[float]] = {key: [] for key in scores}
        for number in range(1, TIMING_PASSES + 1):
            with telemetry.observe_experiment_pass("timing", _IngestionWaitingError):
                async for variant, query in progress.searches(number):
                    response = await self._search(plan, variant, query)
                    latencies[variant.label, query.key].append(response.timings_ms.total)
            await self._queue.check_source(plan.source)

        results = [
            _result(
                variant,
                query,
                scores[variant.label, query.key],
                latencies[variant.label, query.key],
            )
            for variant in plan.variants
            for query in plan.queries
        ]
        summary = await asyncio.to_thread(
            aggregate,
            [
                VariantMeasurements(
                    variant.label,
                    variant.mode.value,
                    [r.measurement for r in results if r.variant_label == variant.label],
                )
                for variant in plan.variants
            ],
        )
        provenance = await describe_run(self._engine, self._settings, plan, TIMING_PASSES)
        await progress.report()
        await self._queue.finish(claim, plan, results, summary, provenance)

    def _check_index(self, plan: Plan) -> None:
        """Make sure that the chunks were made with the settings and the model of this worker.

        Otherwise the provenance would be wrong, and vectors of two models would be compared.
        """
        revision = plan.source.fingerprint.rpartition(":")[0]
        if fingerprint(revision, self._settings) != plan.source.fingerprint:
            raise ExperimentError(
                f"The source {plan.source.name!r} was ingested with other settings or another "
                "model than the worker uses now. Submit it again before measuring"
            )

    async def _check_relevant_keys(self, plan: Plan) -> None:
        """A key that does not exist could never be found, which would look like bad retrieval."""
        wanted = {key for query in plan.queries for key in query.relevant}
        async with self._engine.connect() as connection:
            found = await connection.scalars(
                select(Chunk.chunk_key).where(
                    Chunk.source_id == plan.source.id, Chunk.chunk_key.in_(wanted)
                )
            )
            missing = sorted(wanted.difference(found))
        if missing:
            # Says so if the chunks are missing because they were just replaced.
            await self._queue.check_source(plan.source)
            listed = ", ".join(missing[:_MAX_LISTED_KEYS])
            if len(missing) > _MAX_LISTED_KEYS:
                listed += f" and {len(missing) - _MAX_LISTED_KEYS} more"
            raise ExperimentError(
                f"The source {plan.source.name!r} has no chunk with these relevant keys: {listed}"
            )

    async def _search(self, plan: Plan, variant: Variant, query: PlannedQuery) -> SearchResponse:
        try:
            # Thousands of them would bury the searches of people, and exporting them meanwhile
            # would disturb the latencies. The experiment keeps its own measurements.
            with telemetry.searches_unobserved():
                return await search(
                    self._engine,
                    self._embedder,
                    query.text,
                    variant.search_config(plan.source.id),
                    limit=RESULTS,
                    timeout_seconds=self._settings.search_timeout_seconds,
                )
        except SearchTimeoutError:
            raise ExperimentError(
                f"The search for {query.key!r} with {variant.label!r} took too long"
            ) from None


class _Progress:
    """Hands out the searches of each pass and reports how many are over."""

    def __init__(self, queue: ExperimentQueue, claim: ExperimentClaim, plan: Plan) -> None:
        self._queue = queue
        self._claim = claim
        self._plan = plan
        self._done = 0
        self._total = len(plan.queries) * len(plan.variants) * (1 + TIMING_PASSES)
        self._reported = float("-inf")

    async def searches(self, number: int) -> AsyncIterator[tuple[Variant, PlannedQuery]]:
        for search_ in _in_order(self._plan, number):
            if time.monotonic() - self._reported >= _REPORT_SECONDS:
                await self.report()
                if not self._claim.last_attempt and await self._queue.ingestion_is_waiting():
                    raise _IngestionWaitingError
            yield search_
            self._done += 1

    async def report(self) -> None:
        await self._queue.report_progress(self._claim, self._done, self._total)
        self._reported = time.monotonic()


def _in_order(plan: Plan, number: int) -> Iterator[tuple[Variant, PlannedQuery]]:
    for index, query in enumerate(plan.queries):
        order = variant_order(len(plan.variants), query=index, number=number, passes=TIMING_PASSES)
        for variant in order:
            yield plan.variants[variant], query


@dataclass(frozen=True, slots=True)
class _Score:
    recall_at_5: float
    recall_at_10: float
    mrr_at_10: float
    ndcg_at_10: float
    first_relevant_rank: int | None


def _score(query: PlannedQuery, response: SearchResponse) -> _Score:
    retrieved = [result.chunk_key for result in response.results]
    return _Score(
        recall_at_5=recall_at_k(retrieved, query.relevant, 5),
        recall_at_10=recall_at_k(retrieved, query.relevant, 10),
        mrr_at_10=reciprocal_rank_at_k(retrieved, query.relevant, 10),
        ndcg_at_10=ndcg_at_k(retrieved, query.relevant, 10),
        first_relevant_rank=first_relevant_rank(retrieved, query.relevant),
    )


def _result(
    variant: Variant, query: PlannedQuery, score: _Score, latencies: list[float]
) -> QueryResult:
    return QueryResult(
        variant_label=variant.label,
        query=query,
        measurement=QueryMeasurement(
            query_id=query.key,
            category=query.category,
            recall_at_5=score.recall_at_5,
            recall_at_10=score.recall_at_10,
            mrr_at_10=score.mrr_at_10,
            ndcg_at_10=score.ndcg_at_10,
            latencies_ms=tuple(latencies),
        ),
        first_relevant_rank=score.first_relevant_rank,
    )
