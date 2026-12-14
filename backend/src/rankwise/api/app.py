import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from rankwise import __version__, telemetry
from rankwise.api import docs
from rankwise.api.auth import AuthenticationMiddleware, create_authenticator
from rankwise.api.errors import install_error_handlers
from rankwise.api.queue_depth import report_queue_depth
from rankwise.api.routers import eval_sets, experiments, health, search, session, sources
from rankwise.api.security import RequestSecurityMiddleware
from rankwise.api.uploads import UploadSlots
from rankwise.config import Settings
from rankwise.db.session import create_engine, create_session_factory
from rankwise.embedding import Embedder, artifacts
from rankwise.embedding.check import check_inference
from rankwise.embedding.onnx import OnnxEmbedder

logger = logging.getLogger(__name__)
_SERVICE = "rankwise-api"


def _load_model(settings: Settings) -> Embedder:
    embedder = OnnxEmbedder(settings.embedding_model_dir)
    logger.info(
        "embedding model loaded: %s@%s", artifacts.MODEL_REPOSITORY, artifacts.MODEL_REVISION
    )
    return embedder


async def _prepare_embedder(settings: Settings, embedder: Embedder | None) -> Embedder | None:
    """Return an embedder that passed a real inference.

    Returns None after a failure, so that the API starts and /api/health can report the problem.
    """
    try:
        if embedder is None:
            embedder = await asyncio.to_thread(_load_model, settings)
        await asyncio.to_thread(check_inference, embedder)
    except Exception:
        logger.exception("embedding model is not usable")
        return None
    return embedder


def create_app(settings: Settings | None = None, embedder: Embedder | None = None) -> FastAPI:
    """Build the application. `embedder` replaces the bundled model, which tests use."""
    settings = settings or Settings()
    authenticator = create_authenticator(settings)
    telemetry.configure_logging(_SERVICE, settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings.database_url)
        try:
            app.state.settings = settings
            app.state.authenticator = authenticator
            app.state.engine = engine
            app.state.session_factory = create_session_factory(engine)
            app.state.upload_slots = UploadSlots(settings.max_concurrent_uploads)
            app.state.embedder = await _prepare_embedder(settings, embedder)
            async with telemetry.telemetry(_SERVICE), report_queue_depth(engine):
                yield
        finally:
            app.state.embedder = None
            await engine.dispose()

    app = FastAPI(
        title="Rankwise",
        version=__version__,
        lifespan=lifespan,
        openapi_url="/api/openapi.json",
        # Served by `rankwise.api.docs`, without a CDN.
        docs_url=None,
        redoc_url=None,
        telemetry=telemetry.FASTAPI_TELEMETRY,
    )
    install_error_handlers(app)
    docs.describe_authentication(app)
    # The last one added sees a request first. So a cookie is looked at only after the check that
    # the request does not come from another site.
    app.add_middleware(AuthenticationMiddleware, authenticator=authenticator)
    app.add_middleware(RequestSecurityMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(telemetry.TelemetryMiddleware)
    app.include_router(health.router, prefix="/api")
    app.include_router(session.router, prefix="/api")
    app.include_router(sources.router, prefix="/api")
    app.include_router(search.router, prefix="/api")
    app.include_router(eval_sets.router, prefix="/api")
    app.include_router(experiments.router, prefix="/api")
    app.include_router(docs.router, prefix="/api")
    return app
