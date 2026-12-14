"""What the routers share: database sessions and limits on request bodies."""

import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from http import HTTPStatus
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, Response
from fastapi.routing import APIRoute
from psycopg.errors import QueryCanceled
from sqlalchemy import Connection, event, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import Message

logger = logging.getLogger(__name__)

_MAX_JSON_BYTES = 64 * 1024
_RETRY_AFTER_SECONDS = 10


async def _get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Give a session whose statements end after a time, so that none keeps a connection busy."""
    async with request.app.state.session_factory() as session:
        _limit_statements(session, request.app.state.settings.statement_timeout_seconds)
        try:
            yield session
        except OperationalError as error:
            if not isinstance(error.orig, QueryCanceled):
                raise
            logger.warning("a statement exceeded the time limit: %s", request.scope["route"].path)
            raise HTTPException(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "The database took too long to answer. Try again later",
                headers={"Retry-After": str(_RETRY_AFTER_SECONDS)},
            ) from None


def _limit_statements(session: AsyncSession, seconds: float) -> None:
    """Apply the limit to each transaction. It ends with it, so the pool never sees it."""
    timeout = f"{max(1, round(seconds * 1000))}ms"

    @event.listens_for(session.sync_session, "after_begin")
    def limit(_session: object, _transaction: object, connection: Connection) -> None:
        connection.execute(select(func.set_config("statement_timeout", timeout, True)))


Session = Annotated[AsyncSession, Depends(_get_session)]


def limited(request: Request, max_bytes: int) -> Request:
    """Return the request with a body that fails as soon as it is longer than allowed."""
    received = 0

    async def receive() -> Message:
        nonlocal received
        message = await request.receive()
        received += len(message.get("body", b""))
        if received > max_bytes:
            raise too_large(max_bytes)
        return message

    return Request(request.scope, receive)


def too_large(max_bytes: int) -> HTTPException:
    return HTTPException(
        HTTPStatus.REQUEST_ENTITY_TOO_LARGE, f"The request is larger than {max_bytes} bytes"
    )


class SmallBodyRoute(APIRoute):
    """A route with a JSON body. Without this, FastAPI reads a body of any size into memory."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def handle_limited(request: Request) -> Response:
            return await handle(limited(request, _MAX_JSON_BYTES))

        return handle_limited
