"""The worker process: claims sources one after another until it is told to stop."""

import asyncio
import ctypes
import logging
import signal
import sys

from rankwise.config import Settings
from rankwise.db.session import create_engine, create_session_factory
from rankwise.embedding.check import check_inference
from rankwise.embedding.onnx import OnnxEmbedder
from rankwise.ingest.pipeline import Pipeline
from rankwise.ingest.queue import JobQueue
from rankwise.telemetry import telemetry

logger = logging.getLogger(__name__)


async def work(queue: JobQueue, pipeline: Pipeline, poll_seconds: float) -> None:
    """Process the queue for ever. A database outage is waited out."""
    while True:
        try:
            claim = await queue.claim()
            if claim is not None:
                await pipeline.run(claim)
                continue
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
    """Run until SIGTERM or Ctrl+C, then give an unfinished source back to the queue."""
    _hide_environment()
    if sys.platform != "win32":
        task = asyncio.current_task()
        assert task is not None  # noqa: S101 - this is a coroutine
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)

    engine = create_engine(settings.database_url)
    try:
        embedder = await asyncio.to_thread(OnnxEmbedder, settings.embedding_model_dir)
        await asyncio.to_thread(check_inference, embedder)
        queue = JobQueue(
            create_session_factory(engine),
            settings.worker_lease_seconds,
            settings.worker_max_attempts,
        )
        logger.info("worker ready")
        async with telemetry("rankwise-worker"):
            await work(queue, Pipeline(settings, queue, embedder), settings.worker_poll_seconds)
    except asyncio.CancelledError:
        logger.info("worker stopped")
    finally:
        await engine.dispose()
