import asyncio
import logging
from http import HTTPStatus
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from rankwise import __version__

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])

type Status = Literal["ok", "error"]


class Health(BaseModel):
    status: Status
    database: Status
    embedder: Status
    version: str


async def _check_database(engine: AsyncEngine, timeout_seconds: float) -> Status:
    try:
        async with asyncio.timeout(timeout_seconds), engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except Exception:
        logger.warning("database health check failed", exc_info=True)
        return "error"
    return "ok"


@router.get("/health", responses={HTTPStatus.SERVICE_UNAVAILABLE.value: {"model": Health}})
async def get_health(request: Request, response: Response) -> Health:
    """Report readiness: 200 when every dependency works, 503 with the same body otherwise."""
    state = request.app.state
    database = await _check_database(state.engine, state.settings.health_timeout_seconds)
    embedder: Status = "error" if state.embedder is None else "ok"
    healthy = database == "ok" and embedder == "ok"
    if not healthy:
        response.status_code = HTTPStatus.SERVICE_UNAVAILABLE
    return Health(
        status="ok" if healthy else "error",
        database=database,
        embedder=embedder,
        version=__version__,
    )
