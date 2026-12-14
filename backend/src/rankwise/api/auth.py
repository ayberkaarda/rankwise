"""Who may use the API: whoever has the access token, or a session that was started with it.

Programs send the token with every request. Browsers exchange it for a session once, because a token
within reach of a page could be taken by any script that ever runs there. The cookie of a session is
random, so it says nothing about the token, not even to someone who can try tokens offline.
"""

import hashlib
import hmac
import math
import re
import secrets
import time
from collections import deque
from collections.abc import Callable, Iterable
from http import HTTPStatus

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from rankwise.api import docs
from rankwise.api.errors import error_response
from rankwise.config import Settings

COOKIE = "rankwise_session"
SESSION_SECONDS = 12 * 60 * 60
MAX_WRONG_TOKENS = 10
CHALLENGE = {"WWW-Authenticate": "Bearer"}
# What answers without credentials. Everything else is refused, also what does not exist.
OPEN_ROUTES: dict[str, frozenset[str]] = {
    # For the health checks of Compose. It names the parts that work and nothing about the content.
    "/api/health": frozenset({"GET"}),
    # Signing in, asking whether one is, and signing out.
    "/api/session": frozenset({"GET", "POST", "DELETE"}),
    # The reference describes the API, which is public anyway.
    "/api/docs": frozenset({"GET", "HEAD"}),
    "/api/openapi.json": frozenset({"GET", "HEAD"}),
    # Each file by its name, so that nothing else below /api/docs is open by accident.
    **{f"/api/docs/{name}": frozenset({"GET", "HEAD"}) for name in docs.FILES},
}

_MAX_SESSIONS = 1000
_ATTEMPT_WINDOW_SECONDS = 60
# The characters of a bearer token in RFC 6750, which need no quoting anywhere a token goes.
# deploy/database/access-token.sh has the same rule.
_USABLE_TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]{24,1024}")


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).digest()


class Authenticator:
    """Knows the token and the sessions. They are in memory, so they end when the API stops.

    That is also how another token ends them, because the API reads its token when it starts.
    """

    def __init__(self, token: str, clock: Callable[[], float] = time.time) -> None:
        # Digests, so that the length of a comparison says nothing about the length of the token.
        self._token = _digest(token)
        self._clock = clock
        # From the digest of a session to its end. The oldest is first.
        self._sessions: dict[bytes, float] = {}
        self._wrong_tokens: deque[float] = deque(maxlen=MAX_WRONG_TOKENS)

    def is_token(self, candidate: str) -> bool:
        return hmac.compare_digest(_digest(candidate), self._token)

    def has_session(self, candidates: Iterable[str]) -> bool:
        now = self._clock()
        return any(self._sessions.get(_digest(candidate), 0) > now for candidate in candidates)

    def start_session(self) -> str:
        now = self._clock()
        self._sessions = {key: end for key, end in self._sessions.items() if end > now}
        while len(self._sessions) >= _MAX_SESSIONS:
            del self._sessions[next(iter(self._sessions))]
        session = secrets.token_urlsafe(32)
        self._sessions[_digest(session)] = now + SESSION_SECONDS
        return session

    def end_sessions(self, candidates: Iterable[str]) -> None:
        for candidate in candidates:
            self._sessions.pop(_digest(candidate), None)

    def note_wrong_token(self) -> None:
        self._wrong_tokens.append(self._clock())

    def seconds_until_next_attempt(self) -> int:
        """0 if another wrong token would still get the ordinary answer.

        The limit is for all callers together, because behind a proxy they all look the same. So it
        must never stand in the way of the right token: any program on the machine could use it to
        keep everyone out. What makes guessing hopeless is the length of the token.
        """
        if len(self._wrong_tokens) < MAX_WRONG_TOKENS:
            return 0
        remaining = self._wrong_tokens[0] + _ATTEMPT_WINDOW_SECONDS - self._clock()
        return max(0, min(math.ceil(remaining), _ATTEMPT_WINDOW_SECONDS))

    def admits(self, headers: Headers) -> bool:
        """Tell whether a request carries credentials. If there is a header, only it counts."""
        authorizations = headers.getlist("authorization")
        if authorizations:
            scheme, _, token = authorizations[0].partition(" ")
            return len(authorizations) == 1 and scheme.lower() == "bearer" and self.is_token(token)
        return self.has_session(session_cookies(headers))


def create_authenticator(settings: Settings) -> Authenticator:
    """Raise ValueError if there is no token, or one that could be guessed or not be sent."""
    token = settings.access_token.get_secret_value() if settings.access_token else ""
    if not _USABLE_TOKEN.fullmatch(token):
        raise ValueError(
            "RANKWISE_ACCESS_TOKEN, or the file that RANKWISE_ACCESS_TOKEN_FILE names, must hold a "
            "token of 24 to 1024 characters out of A-Z a-z 0-9 . _ ~ + / = -"
        )
    return Authenticator(token)


def session_cookies(headers: Headers) -> list[str]:
    """All cookies with the name of the session.

    Cookies are shared by all ports of a host. So another program on localhost can add one of the
    same name, which must not hide the right one.
    """
    pairs = (
        pair.strip().partition("=")
        for line in headers.getlist("cookie")
        for pair in line.split(";")
    )
    return [value for name, _, value in pairs if name == COOKIE and value][:10]


def _unstored(send: Send) -> Send:
    """Keep browsers and caches from storing an answer, which is for one person at one time."""

    async def send_unstored(message: Message) -> None:
        if message["type"] == "http.response.start":
            MutableHeaders(scope=message)["Cache-Control"] = "private, no-store"
        await send(message)

    return send_unstored


class AuthenticationMiddleware:
    """Refuses requests without credentials before they are routed and before a body is read."""

    def __init__(self, app: ASGIApp, authenticator: Authenticator) -> None:
        self._app = app
        self._authenticator = authenticator

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._app(scope, receive, send)
        elif scope["type"] != "http":
            # There are no WebSockets. If there ever are, they have to come by here first.
            await send({"type": "websocket.close", "code": 1008})
        elif scope["method"] in OPEN_ROUTES.get(scope["path"], ()):
            await self._app(scope, receive, send)
        elif self._authenticator.admits(Headers(scope=scope)):
            await self._app(scope, receive, _unstored(send))
        else:
            response = error_response(
                HTTPStatus.UNAUTHORIZED,
                "unauthenticated",
                "Sign in, or send the access token as a bearer token",
            )
            response.headers.update(CHALLENGE)
            await response(scope, receive, _unstored(send))
