"""Database transactions for searching, with settings that end with them."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from rankwise.search.models import SearchConfig


@asynccontextmanager
async def search_connection(
    engine: AsyncEngine,
    config: SearchConfig,
    statement_timeout: float,
    *,
    one_snapshot: bool = False,
) -> AsyncIterator[AsyncConnection]:
    """Check out a connection whose statements may take up to `statement_timeout` seconds each.

    With `one_snapshot` all statements see the same state of the database.
    """
    async with engine.connect() as connection:
        if one_snapshot:
            await connection.execution_options(isolation_level="REPEATABLE READ")
        settings = {
            "statement_timeout": f"{max(1, round(statement_timeout * 1000))}ms",
            # A generic plan knows neither the limit nor how common the words are.
            "plan_cache_mode": "force_custom_plan",
            "hnsw.ef_search": str(config.ef_search),
            # Filters apply after the index scan. Without this, a selective filter would leave only
            # the few matching rows among the nearest ef_search.
            "hnsw.iterative_scan": "relaxed_order",
        }
        # The last argument limits them to the transaction, so the pool never sees them.
        await connection.execute(
            select(*(func.set_config(name, value, True) for name, value in settings.items()))
        )
        yield connection
