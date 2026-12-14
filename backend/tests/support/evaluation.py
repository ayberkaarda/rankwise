"""A small evaluated source whose results are easy to tell in advance."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from rankwise.config import Settings
from rankwise.db.models import Experiment, ExperimentQueryResult, Source
from rankwise.db.session import create_session_factory
from rankwise.evaluation.golden import GoldenQuery, GoldenSet
from rankwise.evaluation.queue import ExperimentQueue, submit_experiment
from rankwise.evaluation.runner import ExperimentRunner
from rankwise.evaluation.sets import import_golden
from rankwise.evaluation.variants import DEFAULT_VARIANTS, Variant
from rankwise.ingest.pipeline import fingerprint
from tests.support.corpus import Passage, add_source
from tests.support.hash_embedder import HashEmbedder

PASSAGES = [
    Passage("a.py#retry", "retry request with exponential backoff", "a.py"),
    Passage("a.py#jitter", "add random jitter to the backoff delay", "a.py"),
    Passage("b.py#breaker", "circuit breaker opens after repeated failures", "b.py"),
    Passage("b.py#half_open", "breaker lets one trial request through", "b.py"),
    Passage("c.py#limiter", "token bucket limits the request rate", "c.py"),
    Passage("c.py#parse", "parse yaml configuration file", "c.py"),
]
GOLDEN = GoldenSet(
    "small",
    "Six chunks",
    (
        GoldenQuery("id-jitter", "jitter", "identifier", ("a.py#jitter",)),
        GoldenQuery("kw-backoff", "backoff", "keyword", ("a.py#jitter", "a.py#retry")),
        GoldenQuery("kw-yaml", "yaml", "keyword", ("c.py#parse",)),
        # The right answer shares no word with the query.
        GoldenQuery("pa-trial", "probing again", "paraphrase", ("b.py#half_open",)),
    ),
)


@dataclass
class Lab:
    settings: Settings
    engine: AsyncEngine
    source_id: uuid.UUID
    eval_set_id: uuid.UUID

    @classmethod
    async def create(
        cls, settings: Settings, engine: AsyncEngine, golden: GoldenSet = GOLDEN
    ) -> "Lab":
        source = await add_source(engine, PASSAGES)
        async with create_session_factory(engine).begin() as session:
            await session.execute(
                update(Source).values(
                    fingerprint=fingerprint("v1", settings), ingested_at=datetime.now(UTC)
                )
            )
            imported = await import_golden(session, golden, source.id)
        return cls(settings, engine, source.id, imported.id)

    @property
    def sessions(self) -> async_sessionmaker[AsyncSession]:
        return create_session_factory(self.engine)

    @property
    def queue(self) -> ExperimentQueue:
        return ExperimentQueue(self.sessions, lease_seconds=60, max_attempts=3)

    def runner(self) -> ExperimentRunner:
        return ExperimentRunner(self.settings, self.engine, self.queue, HashEmbedder())

    async def submit(self, variants: Sequence[Variant] = DEFAULT_VARIANTS) -> uuid.UUID:
        async with self.sessions.begin() as session:
            return await submit_experiment(
                session, name="modes", eval_set_id=self.eval_set_id, variants=variants
            )

    async def work(self) -> bool:
        claim = await self.queue.claim()
        if claim is not None:
            await self.runner().run(claim)
        return claim is not None

    async def experiment(self, experiment_id: uuid.UUID) -> Experiment:
        async with self.sessions() as session:
            return await session.get_one(Experiment, experiment_id)

    async def change_source(self, **values: Any) -> None:
        async with self.sessions.begin() as session:
            await session.execute(
                update(Source).where(Source.id == self.source_id).values(**values)
            )

    async def expire_lease(self) -> None:
        async with self.sessions.begin() as session:
            await session.execute(update(Experiment).values(lease_expires_at=func.now()))

    async def count_results(self, experiment_id: uuid.UUID) -> int:
        async with self.sessions() as session:
            count = await session.scalar(
                select(func.count()).where(ExperimentQueryResult.experiment_id == experiment_id)
            )
        return count or 0
