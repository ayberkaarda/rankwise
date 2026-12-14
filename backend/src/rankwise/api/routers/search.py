import uuid
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import AfterValidator

from rankwise.config import MAX_RESULTS
from rankwise.search.models import FusionMethod, SearchConfig, SearchMode, SearchResponse
from rankwise.search.query import MAX_QUERY_CHARS, validate_query
from rankwise.search.service import EmbedderUnavailableError, SearchTimeoutError, search

router = APIRouter(tags=["search"])


@router.get(
    "/search",
    response_model=SearchResponse,
    responses={
        HTTPStatus.SERVICE_UNAVAILABLE.value: {
            "description": "The embedding model is not available (`service_unavailable`) or the "
            "search took too long (`search_timeout`)"
        }
    },
)
async def get_search(
    request: Request,
    q: Annotated[
        str,
        AfterValidator(validate_query),
        Query(
            description=f'Up to {MAX_QUERY_CHARS} characters. `"a phrase"` is required as a whole, '
            "`-word` is excluded, `OR` separates alternatives. Other words are optional."
        ),
    ],
    k: Annotated[int, Query(ge=1, le=MAX_RESULTS, description="Number of results")] = 10,
    mode: SearchMode = SearchMode.HYBRID,
    fusion: Annotated[FusionMethod, Query(description="Hybrid mode only")] = FusionMethod.RRF,
    alpha: Annotated[
        float, Query(ge=0, le=1, description="Weight of the vector side in weighted fusion")
    ] = 0.5,
    source: Annotated[
        uuid.UUID | None, Query(description="Search one source only. An unknown id has no results.")
    ] = None,
) -> SearchResponse | JSONResponse:
    """Search all stored chunks and explain every result.

    A source that is being updated, or whose update failed, is searched as it was last ingested.

    Quoted phrases and exclusions hold for every result, also for those that only the vector side
    found. With `OR` a result has to satisfy one alternative. An alternative of plain words does not
    restrict the vector side. An alternative of exclusions only, such as `OR -word`, lets the vector
    side return chunks without that word but adds no keyword results.
    """
    state = request.app.state
    config = SearchConfig(
        mode=mode,
        fusion=fusion,
        alpha=alpha,
        rrf_k=state.settings.search_rrf_k,
        candidates=state.settings.search_candidates,
        ef_search=state.settings.search_ef_search,
        source_id=source,
    )
    try:
        return await search(
            state.engine,
            state.embedder,
            q,
            config,
            limit=k,
            timeout_seconds=state.settings.search_timeout_seconds,
        )
    except SearchTimeoutError:
        error = {"code": "search_timeout", "message": "The search took too long"}
        return JSONResponse({"error": error}, HTTPStatus.SERVICE_UNAVAILABLE)
    except EmbedderUnavailableError:
        raise HTTPException(
            HTTPStatus.SERVICE_UNAVAILABLE,
            "The embedding model is not available; only keyword mode works",
        ) from None
