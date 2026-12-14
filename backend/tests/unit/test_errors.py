import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from rankwise.api.errors import install_error_handlers


@pytest.fixture
def app() -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/items/{item_id}")
    async def get_item(item_id: int) -> None:
        if item_id == 0:
            raise RuntimeError("secret detail")
        raise HTTPException(409, "already running", headers={"Retry-After": "5"})

    return app


@pytest.fixture
def client(app: FastAPI) -> AsyncClient:
    transport = ASGITransport(app, raise_app_exceptions=False)
    return AsyncClient(transport=transport, base_url="http://test")


async def test_unknown_route(client: AsyncClient) -> None:
    response = await client.get("/nothing")

    assert response.status_code == 404
    assert response.json() == {"error": {"code": "not_found", "message": "Not Found"}}


async def test_http_exception_keeps_status_and_headers(client: AsyncClient) -> None:
    response = await client.get("/items/1")

    assert response.status_code == 409
    assert response.headers["retry-after"] == "5"
    assert response.json() == {"error": {"code": "conflict", "message": "already running"}}


async def test_validation_error_names_the_field(client: AsyncClient) -> None:
    response = await client.get("/items/abc")

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert "path.item_id" in body["error"]["message"]


async def test_unexpected_error_hides_the_detail(client: AsyncClient) -> None:
    response = await client.get("/items/0")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "secret" not in response.text
