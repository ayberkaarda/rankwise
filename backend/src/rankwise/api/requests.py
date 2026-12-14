"""What the routers share: database sessions and limits on request bodies."""

from collections.abc import AsyncIterator, Callable, Coroutine
from http import HTTPStatus
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, Response
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import Message

_MAX_JSON_BYTES = 64 * 1024


async def _get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.session_factory() as session:
        yield session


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
