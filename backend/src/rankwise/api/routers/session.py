"""Signing in and out. A browser exchanges the access token for the cookie of a session."""

import json
from http import HTTPStatus

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from rankwise.api.auth import CHALLENGE, COOKIE, SESSION_SECONDS, Authenticator, session_cookies
from rankwise.api.errors import error_response
from rankwise.api.requests import limited

router = APIRouter(prefix="/session", tags=["session"])

_MAX_BODY_BYTES = 8 * 1024
_NO_STORE = {"Cache-Control": "no-store"}


class SessionState(BaseModel):
    signed_in: bool


_SIGN_IN_BODY = {
    "security": [],
    "requestBody": {
        "required": True,
        "content": {
            "application/json": {
                "schema": {
                    "type": "object",
                    "required": ["token"],
                    "properties": {"token": {"type": "string", "format": "password"}},
                }
            }
        },
    },
}


def _authenticator(request: Request) -> Authenticator:
    authenticator: Authenticator = request.app.state.authenticator
    return authenticator


@router.get("", openapi_extra={"security": []})
async def get_session(request: Request, response: Response) -> SessionState:
    """Tell whether this request is signed in, with a session or with the token."""
    response.headers.update(_NO_STORE)
    return SessionState(signed_in=_authenticator(request).admits(request.headers))


@router.post("", status_code=HTTPStatus.NO_CONTENT, openapi_extra=_SIGN_IN_BODY)
async def sign_in(request: Request) -> Response:
    """Exchange the access token for a session of twelve hours, kept in a cookie.

    Answers 401 `invalid_token` for a wrong token, and 429 `too_many_attempts` for further wrong
    ones after ten within a minute. The right token always works.
    """
    authenticator = _authenticator(request)
    token = await _read_token(request)
    if not authenticator.is_token(token):
        if seconds := authenticator.seconds_until_next_attempt():
            refusal = error_response(
                HTTPStatus.TOO_MANY_REQUESTS,
                "too_many_attempts",
                "Too many wrong tokens. Try again later",
            )
            refusal.headers["Retry-After"] = str(seconds)
            return refusal
        authenticator.note_wrong_token()
        refusal = error_response(
            HTTPStatus.UNAUTHORIZED, "invalid_token", "This is not the access token"
        )
        refusal.headers.update(CHALLENGE)
        return refusal
    authenticator.end_sessions(session_cookies(request.headers))
    response = Response(status_code=HTTPStatus.NO_CONTENT, headers=_NO_STORE)
    _set_cookie(request, response, authenticator.start_session(), SESSION_SECONDS)
    return response


@router.delete("", status_code=HTTPStatus.NO_CONTENT, openapi_extra={"security": []})
async def sign_out(request: Request) -> Response:
    """End the session, also for a copy of its cookie, and remove the cookie."""
    _authenticator(request).end_sessions(session_cookies(request.headers))
    response = Response(status_code=HTTPStatus.NO_CONTENT, headers=_NO_STORE)
    _set_cookie(request, response, "", 0)
    return response


async def _read_token(request: Request) -> str:
    """Read the body by hand, because the usual messages can repeat parts of what was sent."""
    media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if media_type != "application/json":
        raise HTTPException(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Send application/json")
    body = await limited(request, _MAX_BODY_BYTES).body()
    try:
        content = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        # The second one is for a body that nests thousands of levels.
        content = None
    token = content.get("token") if isinstance(content, dict) and len(content) == 1 else None
    if not isinstance(token, str) or not token.isprintable():
        raise HTTPException(
            HTTPStatus.UNPROCESSABLE_ENTITY, 'Send a JSON object with the text "token" only'
        )
    return token


def _set_cookie(request: Request, response: Response, value: str, max_age: int) -> None:
    secure = (
        request.app.state.settings.session_cookie_secure
        or request.url.scheme == "https"
        # A proxy that ends TLS says so. If someone else does, their own cookie is what suffers.
        or request.headers.get("x-forwarded-proto", "").strip().lower() == "https"
    )
    response.set_cookie(
        COOKIE, value, max_age=max_age, path="/api", secure=secure, httponly=True, samesite="strict"
    )
