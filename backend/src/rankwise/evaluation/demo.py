"""Seed the demo: the corpus, its golden set and one experiment over the default variants."""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rankwise.config import Settings
from rankwise.db.models import Experiment, Source, SourceKind, SourceStatus
from rankwise.evaluation.golden import GoldenSet
from rankwise.evaluation.queue import lock_admission, submit_experiment
from rankwise.evaluation.sets import import_golden
from rankwise.evaluation.variants import DEFAULT_EXPERIMENT, DEFAULT_VARIANTS
from rankwise.ingest.demo import DEMO_NAME, DEMO_URI, read_corpus
from rankwise.ingest.pipeline import fingerprint
from rankwise.ingest.queue import Submission, submit_repository


async def seed_demo(session: AsyncSession, settings: Settings, golden: GoldenSet) -> list[str]:
    """Queue what is missing and return one line about each part.

    An unchanged corpus is not queued again, because that would interrupt a running experiment. The
    experiment is queued once per version of the golden set, whatever became of it, so that
    starting the demo again never repeats a measurement.
    """
    source = await _find_unchanged(session, settings) or await submit_repository(
        session, uri=DEMO_URI, identity=DEMO_URI, name=DEMO_NAME
    )
    eval_set = await import_golden(session, golden, source.id)
    await lock_admission(session)
    experiment_id = await session.scalar(
        select(Experiment.id)
        .where(Experiment.eval_set_id == eval_set.id, Experiment.name == DEFAULT_EXPERIMENT)
        .order_by(Experiment.created_at)
        .limit(1)
    )
    if experiment_id is None:
        experiment_id = await submit_experiment(
            session, name=DEFAULT_EXPERIMENT, eval_set_id=eval_set.id, variants=DEFAULT_VARIANTS
        )
    return [
        f"{DEMO_NAME}: {source.status.value} as source {source.id}",
        f"golden set {golden.name}: evaluation set {eval_set.id}",
        f"{DEFAULT_EXPERIMENT}: experiment {experiment_id}",
    ]


async def _find_unchanged(session: AsyncSession, settings: Settings) -> Submission | None:
    """Return the demo source if its chunks are what an ingestion would store now."""
    digest, _ = await asyncio.to_thread(read_corpus, settings.demo_corpus_dir)
    source_id = await session.scalar(
        select(Source.id).where(
            Source.kind == SourceKind.REPO,
            Source.identity == DEMO_URI,
            Source.status == SourceStatus.READY,
            Source.fingerprint == fingerprint(digest, settings),
        )
    )
    return None if source_id is None else Submission(source_id, SourceStatus.READY)
