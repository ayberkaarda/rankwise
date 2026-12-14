import uuid
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import AfterValidator

from rankwise.config import MAX_RESULTS
from rankwise.search.models import FusionMethod, SearchConfig, SearchMode, SearchResponse
from rankwise.search.query import MAX_QUERY_CHARS, validate_query
from rankwise.search.service import EmbedderUnavailableError, search

router = APIRouter(tags=["search"])


@router.get("/search")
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
) -> SearchResponse:
    """Search the chunks of all ready sources and explain every result."""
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
        return await search(state.engine, state.embedder, q, config, limit=k)
    except EmbedderUnavailableError:
        raise HTTPException(
            HTTPStatus.SERVICE_UNAVAILABLE,
            "The embedding model is not available; only keyword mode works",
        ) from None
