"""Nothing but the listed routes answers without the access token or a session."""

import re
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient, Response

from rankwise.api.app import create_app
from rankwise.api.auth import MAX_WRONG_TOKENS, OPEN_ROUTES, SESSION_SECONDS, Authenticator
from rankwise.config import Settings
from tests.support.api import AUTHORIZED, TOKEN
from tests.support.hash_embedder import HashEmbedder

BASE_URL = "http://localhost"


@asynccontextmanager
async def _connect(settings: Settings, **options: Any) -> AsyncIterator[AsyncClient]:
    app = create_app(settings, embedder=HashEmbedder())
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), **{"base_url": BASE_URL} | options) as client,
    ):
        yield client


@pytest.fixture
async def client(database_url: str) -> AsyncIterator[AsyncClient]:
    async with _connect(Settings(database_url=database_url)) as client:
        yield client


async def _sign_in(client: AsyncClient, token: str = TOKEN) -> Response:
    return await client.post("/api/session", json={"token": token})


def _cookie(response: Response) -> Any:
    (header,) = response.headers.get_list("set-cookie")
    return SimpleCookie(header)["rankwise_session"]


def _declared_routes(app: FastAPI) -> set[tuple[str, str]]:
    """Every method and path of the application, found in two ways that have to agree."""

    def walk(routes: Any, prefix: str = "") -> Iterator[tuple[str, str]]:
        for route in routes:
            inner: Any = getattr(route, "original_router", None) or getattr(route, "app", None)
            if isinstance(route, APIRoute) or getattr(route, "methods", None):
                for method in route.methods:
                    yield method, prefix + route.path
            elif getattr(inner, "routes", None):
                context = getattr(route, "include_context", None)
                own = getattr(context, "prefix", "") or getattr(route, "path", "")
                yield from walk(inner.routes, prefix + own)
            else:
                pytest.fail(f"a route of an unknown kind has to be considered: {route!r}")

    return set(walk(app.routes))


# The whole list. Adding to it is a decision about who may read what.
EXPECTED_OPEN = {
    ("GET", "/api/health"),
    ("GET", "/api/session"),
    ("POST", "/api/session"),
    ("DELETE", "/api/session"),
    ("GET", "/api/docs"),
    ("GET", "/api/openapi.json"),
    ("HEAD", "/api/openapi.json"),
}


async def test_every_route_but_the_listed_ones_needs_credentials(client: AsyncClient) -> None:
    transport = client._transport
    assert isinstance(transport, ASGITransport)
    app: Any = transport.app
    routes = _declared_routes(app)
    schema = (await client.get("/api/openapi.json")).json()
    documented = {
        (method.upper(), path) for path, methods in schema["paths"].items() for method in methods
    }
    assert documented <= routes
    assert len(routes) >= 14

    refused: set[tuple[str, str]] = set()
    for method, path in sorted(routes):
        address = re.sub(r"\{\w+\}", "00000000-0000-0000-0000-000000000000", path)
        response = await client.request(method, address)
        if response.status_code == 401 and response.headers.get("www-authenticate") == "Bearer":
            refused.add((method, path))
            if method != "HEAD":
                assert response.json()["error"]["code"] == "unauthenticated", (method, path)

    assert routes - refused == EXPECTED_OPEN
    assert set(schema["paths"]) >= {"/api/search", "/api/sources", "/api/experiments"}


async def test_unknown_paths_need_credentials_too(client: AsyncClient) -> None:
    """Otherwise the answers would tell which routes exist."""
    for path in ("/api/unknown", "/", "/api", "/api/healthy", "/api/health/x", "/api/docsx"):
        assert (await client.get(path)).status_code == 401, path
        assert (await client.get(path, headers=AUTHORIZED)).status_code == 404, path
    # A method that is not listed is not open either.
    assert (await client.post("/api/health")).status_code == 401


@pytest.mark.parametrize(
    "headers",
    [
        [],
        [("Authorization", "Bearer")],
        [("Authorization", "Bearer ")],
        [("Authorization", f"Bearer {TOKEN}x")],
        [("Authorization", f"Bearer {TOKEN[:-1]}")],
        [("Authorization", f"Bearer {TOKEN.upper()}")],
        [("Authorization", TOKEN)],
        [("Authorization", f"Basic {TOKEN}")],
        [("Authorization", f"Bearer {TOKEN}"), ("Authorization", "Bearer other")],
        [("Authorization", "Bearer grüß")],
        [("X-Access-Token", TOKEN)],
        [("Cookie", f"rankwise_session={TOKEN}")],
        [("Cookie", "rankwise_session=")],
    ],
)
async def test_wrong_credentials_are_refused(
    client: AsyncClient, headers: list[tuple[str, str]]
) -> None:
    raw = [(name.encode(), value.encode()) for name, value in headers]

    response = await client.get("/api/sources", headers=raw)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert TOKEN not in response.text


@pytest.mark.parametrize("scheme", ["Bearer", "bearer", "BEARER"])
async def test_the_token_is_accepted_as_a_header(client: AsyncClient, scheme: str) -> None:
    headers = {"Authorization": f"{scheme} {TOKEN}"}

    assert (await client.get("/api/sources", headers=headers)).status_code == 200


async def test_the_token_in_the_address_does_not_count(client: AsyncClient) -> None:
    """Addresses end up in logs and histories."""
    for name in ("token", "access_token"):
        assert (await client.get("/api/sources", params={name: TOKEN})).status_code == 401


async def test_refusal_comes_before_the_body_and_before_validation(client: AsyncClient) -> None:
    parts = 0

    async def body() -> AsyncIterator[bytes]:
        nonlocal parts
        for _ in range(3):
            parts += 1
            yield b"x" * 1000

    response = await client.post(
        "/api/sources",
        content=body(),
        headers={"content-type": "multipart/form-data; boundary=x"},
    )

    assert response.status_code == 401
    assert parts == 0
    assert (await client.get("/api/sources/not-an-id")).status_code == 401
    assert (await client.get("/api/search")).status_code == 401


async def test_signing_in_and_out(client: AsyncClient) -> None:
    assert (await client.get("/api/session")).json() == {"signed_in": False}

    response = await _sign_in(client)

    assert response.status_code == 204
    assert response.content == b""
    assert response.headers["cache-control"] == "no-store"
    cookie = _cookie(response)
    assert cookie["httponly"] is True
    assert cookie["samesite"].lower() == "strict"
    assert cookie["path"] == "/api"
    assert cookie["domain"] == ""
    assert not cookie["secure"]
    assert int(cookie["max-age"]) == SESSION_SECONDS == 12 * 60 * 60
    assert len(cookie.value) >= 32
    assert (await client.get("/api/session")).json() == {"signed_in": True}
    assert (await client.get("/api/sources")).status_code == 200

    copied = {"Cookie": f"rankwise_session={cookie.value}"}
    response = await client.delete("/api/session")

    assert response.status_code == 204
    assert int(_cookie(response)["max-age"]) == 0
    assert (await client.get("/api/session")).json() == {"signed_in": False}
    # The session itself is over, not only the cookie of this browser.
    client.cookies.clear()
    assert (await client.get("/api/sources", headers=copied)).status_code == 401
    assert (await client.delete("/api/session")).status_code == 204


async def test_a_session_says_nothing_about_the_token(client: AsyncClient) -> None:
    values = {_cookie(await _sign_in(client)).value for _ in range(3)}

    assert len(values) == 3
    for value in values:
        assert TOKEN not in value


async def test_a_wrong_header_is_not_saved_by_a_session(client: AsyncClient) -> None:
    await _sign_in(client)

    response = await client.get("/api/sources", headers={"Authorization": "Bearer wrong"})

    assert response.status_code == 401


async def test_another_cookie_of_the_same_name_does_not_sign_out(client: AsyncClient) -> None:
    """Any program on another port of localhost can set one."""
    value = _cookie(await _sign_in(client)).value
    client.cookies.clear()

    headers = {"Cookie": f"rankwise_session=planted; other=1; rankwise_session={value}"}

    assert (await client.get("/api/sources", headers=headers)).status_code == 200


@pytest.mark.parametrize(
    ("base_url", "headers", "configured", "secure"),
    [
        ("http://localhost", {}, False, False),
        ("https://localhost", {}, False, True),
        ("http://localhost", {"X-Forwarded-Proto": "https"}, False, True),
        ("http://localhost", {"X-Forwarded-Proto": "http"}, False, False),
        ("http://localhost", {}, True, True),
    ],
)
async def test_the_cookie_is_secure_where_https_is_used(
    database_url: str, base_url: str, headers: dict[str, str], configured: bool, secure: bool
) -> None:
    settings = Settings(database_url=database_url, session_cookie_secure=configured)
    async with _connect(settings, base_url=base_url) as client:
        response = await client.post("/api/session", json={"token": TOKEN}, headers=headers)

        assert bool(_cookie(response)["secure"]) is secure


async def test_a_cross_site_request_gets_nothing_out_of_a_session(client: AsyncClient) -> None:
    await _sign_in(client)
    # Another port of the same host is the same site for a browser, so it sends the cookie along.
    for headers in (
        {"Sec-Fetch-Site": "same-site"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": "http://localhost:3000"},
    ):
        for method, path in (
            ("POST", "/api/sources"),
            ("POST", "/api/experiments"),
            ("POST", "/api/session"),
            ("DELETE", "/api/session"),
        ):
            response = await client.request(method, path, headers=headers, json={"token": TOKEN})
            assert response.status_code == 403, (method, path, headers)
            assert "set-cookie" not in response.headers
    assert (await client.get("/api/session")).json() == {"signed_in": True}


async def test_wrong_tokens(client: AsyncClient) -> None:
    response = await _sign_in(client, "wrong")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_token"
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize(
    ("content", "content_type", "status"),
    [
        (b"", "application/json", 422),
        (b"{", "application/json", 422),
        (b"[]", "application/json", 422),
        (b"{}", "application/json", 422),
        (b'{"token": 5}', "application/json", 422),
        (b"[" * 4000, "application/json", 422),
        (b'{"token": ' + b"[" * 4000, "application/json", 422),
        (b'{"token": "x", "a-secret-in-a-name": 1}', "application/json", 422),
        (b'{"token": "\xff"}', "application/json", 422),
        (b'{"token": "\\ud800"}', "application/json", 422),
        (f"token={TOKEN}".encode(), "application/x-www-form-urlencoded", 415),
        (b'{"token": "' + b"x" * 10_000 + b'"}', "application/json", 413),
    ],
)
async def test_unreadable_sign_ins(
    client: AsyncClient, content: bytes, content_type: str, status: int
) -> None:
    response = await client.post(
        "/api/session", content=content, headers={"content-type": content_type}
    )

    assert response.status_code == status
    assert set(response.json()["error"]) == {"code", "message"}
    assert "secret" not in response.text
    assert TOKEN not in response.text


@pytest.mark.parametrize("path", ["/api/session", "/api/sources", "/api/experiments"])
@pytest.mark.parametrize("opening", [b"[", b'{"kind":', b'{"variants":['])
async def test_deeply_nested_json_is_not_an_internal_error(
    client: AsyncClient, path: str, opening: bytes
) -> None:
    for size in (4_000, 16_000, 60_000):
        response = await client.post(
            path,
            content=opening * (size // len(opening)),
            headers=AUTHORIZED | {"content-type": "application/json"},
        )
        assert response.status_code in (400, 413, 422), size


async def test_too_many_wrong_tokens(client: AsyncClient) -> None:
    value = _cookie(await _sign_in(client)).value
    client.cookies.clear()
    for _ in range(MAX_WRONG_TOKENS):
        assert (await _sign_in(client, "wrong")).status_code == 401

    for _ in range(3):
        response = await _sign_in(client, "wrong")
        assert response.status_code == 429
        assert response.json()["error"]["code"] == "too_many_attempts"
        assert 0 < int(response.headers["retry-after"]) <= 60
        assert "set-cookie" not in response.headers

    # Otherwise any program on the machine could keep everyone from signing in.
    assert (await _sign_in(client)).status_code == 204
    client.cookies.clear()
    # That does not start the count again.
    assert (await _sign_in(client, "wrong")).status_code == 429
    session = {"Cookie": f"rankwise_session={value}"}
    assert (await client.get("/api/sources", headers=AUTHORIZED)).status_code == 200
    assert (await client.get("/api/sources", headers=session)).status_code == 200


def test_the_limit_and_the_session_end_with_time() -> None:
    now = 1000.0
    authenticator = Authenticator(TOKEN, clock=lambda: now)
    session = authenticator.start_session()
    for _ in range(MAX_WRONG_TOKENS):
        assert authenticator.seconds_until_next_attempt() == 0
        authenticator.note_wrong_token()
    assert authenticator.seconds_until_next_attempt() == 60

    now += 59
    assert authenticator.seconds_until_next_attempt() == 1
    now += 1
    assert authenticator.seconds_until_next_attempt() == 0

    now = 1000.0 + SESSION_SECONDS - 1
    assert authenticator.has_session([session])
    now += 1
    assert not authenticator.has_session([session])


def test_the_number_of_sessions_is_limited() -> None:
    authenticator = Authenticator(TOKEN)
    sessions = [authenticator.start_session() for _ in range(1100)]

    assert not authenticator.has_session(sessions[:100])
    assert authenticator.has_session(sessions[100:101])


async def test_another_token_ends_all_sessions(database_url: str) -> None:
    async with _connect(Settings(database_url=database_url)) as client:
        session = {"Cookie": f"rankwise_session={_cookie(await _sign_in(client)).value}"}
    other = Settings(database_url=database_url, access_token="b" * 24)  # type: ignore[arg-type]
    async with _connect(other) as client:
        assert (await client.get("/api/sources", headers=session)).status_code == 401
        assert (await client.get("/api/sources", headers=AUTHORIZED)).status_code == 401
        assert (await _sign_in(client, "b" * 24)).status_code == 204


@pytest.mark.parametrize(
    "token",
    [
        None,
        "",
        " " * 30,
        "x" * 23,
        "x" * 1025,
        "has spaces in it, quite a few",
        'has-"quotes"-in-it-quite-a-few',
        "ünicode" * 5,
    ],
)
def test_the_api_does_not_start_without_a_usable_token(
    monkeypatch: pytest.MonkeyPatch, token: str | None
) -> None:
    monkeypatch.delenv("RANKWISE_ACCESS_TOKEN")
    if token is not None:
        monkeypatch.setenv("RANKWISE_ACCESS_TOKEN", token)

    with pytest.raises(ValueError, match="RANKWISE_ACCESS_TOKEN") as error:
        create_app(Settings(), embedder=HashEmbedder())

    if token and token.strip():
        assert token not in str(error.value)


@pytest.mark.parametrize("token", ["x" * 24, "x" * 1024, "AZaz09-._~+/=" * 2])
def test_usable_tokens(monkeypatch: pytest.MonkeyPatch, token: str) -> None:
    monkeypatch.setenv("RANKWISE_ACCESS_TOKEN", token)

    assert create_app(Settings(), embedder=HashEmbedder()) is not None


def test_the_token_can_come_from_a_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    file = tmp_path / "token"
    file.write_text("f" * 24 + "\n")

    # An empty variable is none.
    monkeypatch.setenv("RANKWISE_ACCESS_TOKEN", "")
    from_file = Settings(access_token_file=file).access_token
    monkeypatch.setenv("RANKWISE_ACCESS_TOKEN", "v" * 24)
    from_variable = Settings(access_token_file=file).access_token

    assert from_file is not None
    assert from_file.get_secret_value() == "f" * 24
    assert from_variable is not None
    assert from_variable.get_secret_value() == "v" * 24


async def test_secrets_stay_out_of_logs_and_settings(
    client: AsyncClient, capfd: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    value = _cookie(await _sign_in(client)).value
    await client.get("/api/sources", headers=AUTHORIZED)
    await _sign_in(client, "a-wrong-token-that-was-a-typo")
    await client.get("/api/sources", headers={"Authorization": "Bearer a-wrong-token"})

    written = "".join(capfd.readouterr()) + caplog.text + repr(Settings()) + str(Settings())
    for secret in (TOKEN, value, "a-wrong-token"):
        assert secret not in written


async def test_the_reference_has_an_authorize_button(client: AsyncClient) -> None:
    schema = (await client.get("/api/openapi.json")).json()

    schemes = schema["components"]["securitySchemes"]
    assert [(scheme["type"], scheme["scheme"]) for scheme in schemes.values()] == [
        ("http", "bearer")
    ]
    assert schema["security"] == [{name: []} for name in schemes]
    for path, methods in schema["paths"].items():
        for method, operation in methods.items():
            is_open = (method.upper(), path) in EXPECTED_OPEN
            assert (operation.get("security") == []) is is_open, (method, path)


def test_the_list_of_open_routes_is_the_expected_one() -> None:
    assert {
        (method, path) for path, methods in OPEN_ROUTES.items() for method in methods
    } == EXPECTED_OPEN | {("HEAD", "/api/docs")} | {
        (method, f"/api/docs/{name}")
        for method in ("GET", "HEAD")
        for name in ("swagger-ui-bundle.js", "swagger-ui.css", "favicon-32x32.png", "start.js")
    }


async def test_only_the_files_of_the_reference_are_open(client: AsyncClient) -> None:
    page = (await client.get("/api/docs")).text
    files = re.findall(r'(?:src|href)="([^"]+)"', page)
    assert len(files) == 4
    for file in files:
        assert (await client.get(file)).status_code == 200, file
        assert (await client.get(f"{file}/x")).status_code == 401, file
    for name in ("", "unknown.js", "README.md", "start.js/", "../sources", "a/b", "START.JS"):
        assert (await client.get(f"/api/docs/{name}")).status_code == 401, name


async def test_protected_answers_are_not_stored_by_anyone(client: AsyncClient) -> None:
    """A cache in between would hand them to the next person without asking the API."""
    unknown = "/api/sources/00000000-0000-0000-0000-000000000000"
    await _sign_in(client)
    for headers in ({}, AUTHORIZED):
        for path, status in (
            ("/api/sources", 200),
            ("/api/search?q=retry&mode=keyword", 200),
            ("/api/search", 422),
            (unknown, 404),
            ("/api/unknown", 404),
        ):
            response = await client.get(path, headers=headers)
            assert response.status_code == status, path
            assert response.headers.get_list("cache-control") == ["private, no-store"], path
    client.cookies.clear()
    refused = await client.get("/api/sources")
    assert refused.headers.get_list("cache-control") == ["private, no-store"]
    # The files of the reference are the same for everybody.
    assert "no-store" not in (await client.get("/api/docs/start.js")).headers["cache-control"]
