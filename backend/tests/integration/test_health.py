from pathlib import Path

from httpx import ASGITransport, AsyncClient, Response

from rankwise import __version__
from rankwise.api.app import create_app
from rankwise.config import Settings
from rankwise.embedding import Embedder
from tests.support.hash_embedder import HashEmbedder


async def _get_health(settings: Settings, embedder: Embedder | None) -> Response:
    app = create_app(settings, embedder=embedder)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://test") as client,
    ):
        return await client.get("/api/health")


async def test_healthy(database_url: str) -> None:
    response = await _get_health(Settings(database_url=database_url), HashEmbedder())

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "database": "ok",
        "embedder": "ok",
        "version": __version__,
    }


async def test_missing_model_is_reported_and_not_replaced(
    database_url: str, tmp_path: Path
) -> None:
    settings = Settings(database_url=database_url, embedding_model_dir=tmp_path)

    response = await _get_health(settings, embedder=None)

    assert response.status_code == 503
    assert response.json()["status"] == "error"
    assert response.json()["database"] == "ok"
    assert response.json()["embedder"] == "error"


async def test_unreachable_database_is_reported() -> None:
    settings = Settings(database_url="postgresql+psycopg://nobody@127.0.0.1:1/none")

    response = await _get_health(settings, HashEmbedder())

    assert response.status_code == 503
    assert response.json()["database"] == "error"
    assert response.json()["embedder"] == "ok"
