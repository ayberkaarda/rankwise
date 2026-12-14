from pathlib import Path

import numpy as np
import pytest
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import create_engine, text

from rankwise import __version__
from rankwise.api.app import create_app
from rankwise.config import Settings
from rankwise.embedding import Embedder, FloatArray
from tests.support.hash_embedder import HashEmbedder


async def _get_health(settings: Settings, embedder: Embedder | None) -> Response:
    app = create_app(settings, embedder=embedder)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://localhost") as client,
    ):
        return await client.get("/api/health")


class FixedEmbedder(HashEmbedder):
    """Answers every query with the given vector."""

    def __init__(self, vector: FloatArray) -> None:
        self._vector = vector

    def embed_query(self, text: str) -> FloatArray:
        return self._vector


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


async def test_database_without_the_schema_is_reported(empty_database_url: str) -> None:
    response = await _get_health(Settings(database_url=empty_database_url), HashEmbedder())

    assert response.status_code == 503
    assert response.json()["database"] == "error"


async def test_database_at_another_revision_is_reported(database_url: str) -> None:
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("UPDATE alembic_version SET version_num = 'stale'"))
    engine.dispose()

    response = await _get_health(Settings(database_url=database_url), HashEmbedder())

    assert response.status_code == 503
    assert response.json()["database"] == "error"


@pytest.mark.parametrize(
    "vector",
    [
        pytest.param(np.eye(1, 383, dtype=np.float32)[0], id="wrong shape"),
        pytest.param(np.full(384, np.nan, dtype=np.float32), id="not finite"),
        pytest.param(np.full(384, 1.0, dtype=np.float32), id="not normalised"),
    ],
)
async def test_unusable_inference_is_reported(database_url: str, vector: FloatArray) -> None:
    response = await _get_health(Settings(database_url=database_url), FixedEmbedder(vector))

    assert response.status_code == 503
    assert response.json()["database"] == "ok"
    assert response.json()["embedder"] == "error"
