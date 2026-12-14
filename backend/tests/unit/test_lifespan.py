import asyncio
import threading

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine

from rankwise.api import app as app_module
from rankwise.api.app import create_app
from rankwise.config import Settings
from rankwise.db.session import create_engine
from tests.support.hash_embedder import HashEmbedder


@pytest.fixture
def disposed(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Collects the engines that the application disposes."""
    engines: list[object] = []

    def create_watched_engine(database_url: str) -> AsyncEngine:
        engine = create_engine(database_url)
        event.listen(engine.sync_engine, "engine_disposed", engines.append)
        return engine

    monkeypatch.setattr(app_module, "create_engine", create_watched_engine)
    return engines


async def test_shutdown_releases_the_engine_and_the_embedder(disposed: list[object]) -> None:
    app = create_app(Settings(), embedder=HashEmbedder())

    async with app.router.lifespan_context(app):
        assert app.state.embedder is not None
        assert disposed == []

    assert app.state.embedder is None
    assert len(disposed) == 1


async def test_cancelled_startup_disposes_the_engine(
    disposed: list[object], monkeypatch: pytest.MonkeyPatch
) -> None:
    loading = threading.Event()
    release = threading.Event()

    class SlowEmbedder(HashEmbedder):
        def __init__(self, _model_dir: object) -> None:
            loading.set()
            release.wait(timeout=10)

    monkeypatch.setattr(app_module, "OnnxEmbedder", SlowEmbedder)
    app = create_app(Settings())

    async def start() -> None:
        async with app.router.lifespan_context(app):
            pytest.fail("startup was expected to be cancelled")

    startup = asyncio.create_task(start())
    await asyncio.to_thread(loading.wait, 10)
    startup.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await startup

    assert len(disposed) == 1
