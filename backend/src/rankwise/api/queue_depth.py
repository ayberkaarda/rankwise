"""Measures the ingestion queue. The API does it, because a queue grows when no worker runs."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from rankwise import telemetry
from rankwise.db.models import Source, SourceStatus

logger = logging.getLogger(__name__)

_INTERVAL_SECONDS = 5.0
_TIMEOUT_SECONDS = 2.0
_MEASURED = (SourceStatus.QUEUED, SourceStatus.RUNNING)


async def count_jobs(engine: AsyncEngine) -> dict[str, int]:
    statement = (
        select(Source.status, func.count())
        .where(Source.status.in_(_MEASURED))
        .group_by(Source.status)
    )
    async with engine.connect() as connection:
        counts = {status.value: count for status, count in await connection.execute(statement)}
    return {status.value: counts.get(status.value, 0) for status in _MEASURED}


async def _measure(engine: AsyncEngine) -> None:
    while True:
        try:
            async with asyncio.timeout(_TIMEOUT_SECONDS):
                telemetry.record_queue(await count_jobs(engine))
        except Exception:
            # The health check reports a broken database. The gauge has a gap meanwhile.
            logger.debug("the queue could not be measured", exc_info=True)
        await asyncio.sleep(_INTERVAL_SECONDS)


@asynccontextmanager
async def report_queue_depth(engine: AsyncEngine) -> AsyncIterator[None]:
    """Keep the gauge up to date, if anybody receives it."""
    if not telemetry.is_exporting():
        yield
        return
    task = asyncio.create_task(_measure(engine))
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
