"""Check the request authority and browser origin before routing or reading a body."""

import re
from http import HTTPStatus

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from rankwise.api.errors import error_response

_AUTHORITY = re.compile(
    r"(\[[0-9a-f:.]+\]|[a-z0-9.-]+)(?::([0-9]{1,5}))?", re.IGNORECASE | re.ASCII
)
_DEFAULT_PORTS = {"http": 80, "https": 443}
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
_LOCAL_FETCH_SITES = {"same-origin", "none"}


def _authority(value: str) -> tuple[str, int | None] | None:
    match = _AUTHORITY.fullmatch(value)
    if match is None:
        return None
    port = int(match[2]) if match[2] is not None else None
    if port is not None and port > 65535:
        return None
    return match[1].lower(), port


def _origin_matches_host(origin: str, scheme: str, authority: tuple[str, int | None]) -> bool:
    origin_scheme, _, origin_host = origin.partition("://")
    origin_default_port = _DEFAULT_PORTS.get(origin_scheme)
    parsed = _authority(origin_host)
    if origin_default_port is None or parsed is None:
        return False
    host, port = authority
    origin_name, origin_port = parsed
    # After TLS termination, a preserved public Host must include the external port.
    request_port = _DEFAULT_PORTS.get(scheme) if port is None else port
    origin_port = origin_default_port if origin_port is None else origin_port
    return host == origin_name and request_port == origin_port


class RequestSecurityMiddleware:
    def __init__(self, app: ASGIApp, allowed_hosts: tuple[str, ...]) -> None:
        self._app = app
        self._allowed_hosts = frozenset(host.lower() for host in allowed_hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        hosts = headers.getlist("host")
        authority = _authority(hosts[0]) if len(hosts) == 1 else None
        if authority is None or authority[0] not in self._allowed_hosts:
            response = error_response(
                HTTPStatus.MISDIRECTED_REQUEST, "misdirected_request", "Host is not allowed"
            )
            await response(scope, receive, send)
            return

        if scope["method"] not in _SAFE_METHODS:
            sites = headers.getlist("sec-fetch-site")
            # Fetch Metadata also works when a reverse proxy rewrites Host.
            if sites:
                forbidden = len(sites) != 1 or sites[0] not in _LOCAL_FETCH_SITES
            else:
                origins = headers.getlist("origin")
                forbidden = bool(origins) and (
                    len(origins) != 1
                    or not _origin_matches_host(origins[0], scope["scheme"], authority)
                )
            if forbidden:
                response = error_response(
                    HTTPStatus.FORBIDDEN,
                    "cross_site_request",
                    "Cross-origin request is not allowed",
                )
                await response(scope, receive, send)
                return

        await self._app(scope, receive, send)
