"""The API reference loads nothing from elsewhere and runs no inline script."""

import hashlib
import re
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from rankwise.api.app import create_app
from rankwise.config import Settings
from tests.support.api import AUTHORIZED
from tests.support.hash_embedder import HashEmbedder


@pytest.fixture
async def client(database_url: str) -> AsyncIterator[AsyncClient]:
    app = create_app(Settings(database_url=database_url), embedder=HashEmbedder())
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app), base_url="http://127.0.0.1", headers=AUTHORIZED
        ) as client,
    ):
        yield client


async def test_the_page_uses_its_own_origin_only(client: AsyncClient) -> None:
    page = await client.get("/api/docs")

    assert page.status_code == 200
    assert "http:" not in page.text
    assert "https:" not in page.text
    assert re.findall(r"<script(?![^>]*\ssrc=)", page.text) == []
    assert "<style" not in page.text
    assert " style=" not in page.text
    policy = page.headers["content-security-policy"]
    assert "script-src 'self';" in policy
    assert "unsafe" not in policy
    assert "http" not in policy

    addresses = re.findall(r'(?:src|href)="([^"]+)"', page.text)
    assert len(addresses) >= 3
    for address in addresses:
        assert address.startswith("/api/docs/")
        asset = await client.get(address)
        assert asset.status_code == 200, address
        assert len(asset.content) > 0
        assert asset.headers["x-content-type-options"] == "nosniff"


async def test_the_script_reads_the_schema_of_this_api(client: AsyncClient) -> None:
    script = await client.get("/api/docs/start.js")

    assert script.headers["content-type"].startswith("text/javascript")
    assert "/api/openapi.json" in script.text
    schema = (await client.get("/api/openapi.json")).json()
    assert not [path for path in schema["paths"] if "docs" in path]


async def test_the_assets_are_the_pinned_release(client: AsyncClient) -> None:
    from rankwise.api.docs import PINNED

    for name, sha256 in PINNED.items():
        content = (await client.get(f"/api/docs/{name}")).content
        assert hashlib.sha256(content).hexdigest() == sha256, name


@pytest.mark.parametrize("name", ["missing.js", "..%2fdocs.py", "LICENSE", "%2e%2e/docs.py"])
async def test_nothing_else_is_served(client: AsyncClient, name: str) -> None:
    assert (await client.get(f"/api/docs/{name}")).status_code == 404
