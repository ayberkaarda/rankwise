"""The worker process: ingests sources and runs experiments, one at a time, until it is stopped."""

import asyncio
import ctypes
import logging
import signal
import sys
from collections.abc import Awaitable, Callable, Sequence

from rankwise.config import Settings
from rankwise.db.session import create_engine, create_session_factory
from rankwise.embedding.check import check_inference
from rankwise.embedding.onnx import OnnxEmbedder
from rankwise.evaluation.queue import ExperimentQueue
from rankwise.evaluation.runner import ExperimentRunner
from rankwise.ingest.pipeline import Pipeline
from rankwise.ingest.queue import JobQueue
from rankwise.telemetry import telemetry

logger = logging.getLogger(__name__)
_MAX_CONSECUTIVE_INGESTIONS = 3


type Step = Callable[[], Awaitable[bool]]


def ingestion_step(queue: JobQueue, pipeline: Pipeline) -> Step:
    async def step() -> bool:
        claim = await queue.claim()
        if claim is not None:
            await pipeline.run(claim)
        return claim is not None

    return step


def experiment_step(queue: ExperimentQueue, runner: ExperimentRunner) -> Step:
    async def step() -> bool:
        claim = await queue.claim()
        if claim is not None:
            await runner.run(claim)
        return claim is not None

    return step


async def _work_once(steps: Sequence[Step], consecutive_ingestions: int) -> int | None:
    """Return the new ingestion streak, or None when both queues are idle."""
    order: Sequence[int] = range(len(steps))
    if len(steps) > 1 and consecutive_ingestions >= _MAX_CONSECUTIVE_INGESTIONS:
        order = (1, 0, *order[2:])
        consecutive_ingestions = 0
    for index in order:
        if await steps[index]():
            return consecutive_ingestions + 1 if index == 0 else 0
    return None


async def work(steps: Sequence[Step], poll_seconds: float) -> None:
    """Prefer ingestion, giving claimable experiments a turn after three ingestions.

    The first step ingests and the second measures. Each does one job and reports whether it did.
    A database outage is waited out.
    """
    consecutive_ingestions = 0
    while True:
        try:
            streak = await _work_once(steps, consecutive_ingestions)
            if streak is not None:
                consecutive_ingestions = streak
                continue
            consecutive_ingestions = 0
        except Exception:
            logger.exception("the worker could not use the database")
        await asyncio.sleep(poll_seconds)


def _hide_environment() -> None:
    """Keep `/proc/<pid>/environ` and the memory of this process from its own children.

    The parser process runs as the same user. It starts without the database URL, and could
    otherwise look it up here.
    """
    if sys.platform == "linux":
        pr_set_dumpable = 4
        if ctypes.CDLL(None, use_errno=True).prctl(pr_set_dumpable, 0, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "prctl failed")


async def run_worker(settings: Settings) -> None:
    """Run until SIGTERM or Ctrl+C, then give an unfinished job back to the queue."""
    _hide_environment()
    if sys.platform != "win32":
        task = asyncio.current_task()
        assert task is not None  # noqa: S101 - this is a coroutine
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)

    engine = create_engine(settings.database_url)
    try:
        embedder = await asyncio.to_thread(OnnxEmbedder, settings.embedding_model_dir)
        await asyncio.to_thread(check_inference, embedder)
        sessions = create_session_factory(engine)
        sources = JobQueue(sessions, settings.worker_lease_seconds, settings.worker_max_attempts)
        experiments = ExperimentQueue(
            sessions, settings.worker_lease_seconds, settings.worker_max_attempts
        )
        logger.info("worker ready")
        steps = [
            ingestion_step(sources, Pipeline(settings, sources, embedder)),
            experiment_step(experiments, ExperimentRunner(settings, engine, experiments, embedder)),
        ]
        async with telemetry("rankwise-worker"):
            await work(steps, settings.worker_poll_seconds)
    except asyncio.CancelledError:
        logger.info("worker stopped")
    finally:
        await engine.dispose()
