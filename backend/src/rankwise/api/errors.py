"""Every error response has the body `{"error": {"code", "message"}}`."""

import logging
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from rankwise import telemetry

logger = logging.getLogger(__name__)


def _error_response(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status_code)


async def _handle_http_error(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, HTTPException)  # noqa: S101 - guaranteed by the registration below
    response = _error_response(
        exc.status_code, HTTPStatus(exc.status_code).name.lower(), str(exc.detail)
    )
    response.headers.update(exc.headers or {})
    return response


async def _handle_validation_error(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101 - see above
    message = "; ".join(
        f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}" for error in exc.errors()
    )
    return _error_response(HTTPStatus.UNPROCESSABLE_ENTITY, "validation_error", message)


async def _handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    with telemetry.request_span(request.scope):
        logger.error("unhandled error", exc_info=exc)
    return _error_response(
        HTTPStatus.INTERNAL_SERVER_ERROR, "internal_error", "Internal server error"
    )


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(HTTPException, _handle_http_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(Exception, _handle_unexpected_error)
