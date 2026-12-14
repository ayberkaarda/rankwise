from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from rankwise.api.app import create_app
from rankwise.config import Settings
from tests.support.api import AUTHORIZED


@pytest.fixture
def app() -> FastAPI:
    app = create_app(Settings())

    @app.post("/write")
    async def write() -> dict[str, bool]:
        return {"accepted": True}

    return app


@pytest.mark.parametrize(
    ("method", "headers"),
    [
        ("POST", {"Sec-Fetch-Site": "cross-site"}),
        ("PUT", {"Sec-Fetch-Site": "same-site"}),
        ("PATCH", {"Origin": "http://localhost:8480"}),
        ("DELETE", {"Origin": "null"}),
        ("CUSTOM", {"Origin": "https://localhost"}),
        ("POST", {"Origin": "http://other.example:5480", "X-Forwarded-Host": "other.example:5480"}),
        ("POST", {"Origin": "https://rankwise.example"}),
        ("POST", {"Origin": "http://localhost:5480", "Sec-Fetch-Site": "same-site"}),
        ("POST", {"Origin": "http://localhost:5480", "Sec-Fetch-Site": ""}),
    ],
)
async def test_unsafe_cross_origin_requests_are_rejected_before_reading_body(
    app: FastAPI, method: str, headers: dict[str, str]
) -> None:
    body_read = False

    async def body() -> AsyncIterator[bytes]:
        nonlocal body_read
        body_read = True
        yield b"body"

    async with AsyncClient(
        transport=ASGITransport(app), base_url="http://localhost:5480"
    ) as client:
        response = await client.request(
            method,
            "/api/sources",
            headers={"Content-Type": "multipart/form-data; boundary=upload", **headers},
            content=body(),
        )

    assert not body_read
    assert response.status_code == 403
    assert response.json() == {
        "error": {"code": "cross_site_request", "message": "Cross-origin request is not allowed"}
    }


@pytest.mark.parametrize(
    ("url", "host", "headers"),
    [
        ("http://api:8000", "localhost:5480", {"Origin": "http://localhost:5480"}),
        pytest.param(
            "http://api:8000",
            "127.0.0.1:5480",
            {
                "Sec-Fetch-Site": "same-origin",
                "Origin": "https://rankwise.example",
                "X-Forwarded-Proto": "http",
            },
            id="tls-proxy-rewrites-host",
        ),
        pytest.param(
            "http://api:8000",
            "localhost:443",
            {"Origin": "https://localhost"},
            id="tls-proxy-preserves-origin-host-and-port",
        ),
        ("http://localhost", "LOCALHOST:80", {"Origin": "http://localhost"}),
        ("https://localhost", "localhost", {"Origin": "https://localhost:443"}),
        ("http://[::1]:8480", "[::1]:8480", {"Origin": "http://[::1]:8480"}),
        ("http://127.0.0.1:8480", "127.0.0.1:8480", {"Sec-Fetch-Site": "none", "Origin": "null"}),
        ("http://localhost", "localhost", {}),
    ],
)
async def test_same_origin_and_nonbrowser_requests_are_accepted(
    app: FastAPI, url: str, host: str, headers: dict[str, str]
) -> None:
    async with AsyncClient(transport=ASGITransport(app), base_url=url) as client:
        response = await client.post("/write", headers={"Host": host, **AUTHORIZED, **headers})

    assert response.status_code == 200
    assert response.json() == {"accepted": True}


@pytest.mark.parametrize(
    "hosts",
    [
        [],
        ["outside.example:8480"],
        ["localhost:invalid"],
        ["localhost", "outside.example"],
        ["api:8000"],
        ["test"],
        ["testserver"],
    ],
)
async def test_unknown_or_invalid_host_is_rejected_on_reads(app: FastAPI, hosts: list[str]) -> None:
    async with AsyncClient(transport=ASGITransport(app), base_url="http://localhost") as client:
        request = client.build_request("GET", "/api/openapi.json")
        del request.headers["host"]
        request.headers.update([("host", host) for host in hosts])
        response = await client.send(request)

    assert response.status_code == 421
    assert response.json() == {
        "error": {"code": "misdirected_request", "message": "Host is not allowed"}
    }


async def test_allowed_hosts_can_be_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RANKWISE_ALLOWED_HOSTS", '["rankwise.example"]')
    app = create_app(Settings())
    async with AsyncClient(
        transport=ASGITransport(app), base_url="http://rankwise.example"
    ) as client:
        accepted = await client.get("/api/openapi.json", headers={"Sec-Fetch-Site": "cross-site"})
        refused = await client.get("/api/openapi.json", headers={"Host": "localhost"})

    assert accepted.status_code == 200
    assert refused.status_code == 421
