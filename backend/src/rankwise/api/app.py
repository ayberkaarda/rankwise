import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from rankwise import __version__
from rankwise.api.errors import install_error_handlers
from rankwise.api.routers import health, sources
from rankwise.config import Settings
from rankwise.db.session import create_engine, create_session_factory
from rankwise.embedding import Embedder, artifacts
from rankwise.embedding.onnx import OnnxEmbedder

logger = logging.getLogger(__name__)


async def _load_embedder(settings: Settings) -> Embedder | None:
    """Load the model, or return None so that /api/health can report the problem."""
    try:
        embedder = await asyncio.to_thread(OnnxEmbedder, settings.embedding_model_dir)
    except Exception:
        logger.exception("embedding model could not be loaded")
        return None
    logger.info(
        "embedding model ready: %s@%s", artifacts.MODEL_REPOSITORY, artifacts.MODEL_REVISION
    )
    return embedder


def create_app(settings: Settings | None = None, embedder: Embedder | None = None) -> FastAPI:
    """Build the application. `embedder` replaces the bundled model, which tests use."""
    settings = settings or Settings()
    logging.basicConfig(level=settings.log_level, format="%(levelname)s [%(name)s] %(message)s")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings.database_url)
        app.state.settings = settings
        app.state.engine = engine
        app.state.session_factory = create_session_factory(engine)
        app.state.embedder = embedder or await _load_embedder(settings)
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(
        title="Rankwise",
        version=__version__,
        lifespan=lifespan,
        openapi_url="/api/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
    )
    install_error_handlers(app)
    app.include_router(health.router, prefix="/api")
    app.include_router(sources.router, prefix="/api")
    return app
