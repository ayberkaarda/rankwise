import uuid
from http import HTTPStatus

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select

from rankwise.api.requests import Session
from rankwise.db.models import EvalQuery, EvalSet, Source

router = APIRouter(prefix="/eval-sets", tags=["evaluation"])


class EvalSetSummary(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    query_count: int


class EvalSetList(BaseModel):
    items: list[EvalSetSummary]


class EvalQueryView(BaseModel):
    id: str
    query: str
    category: str
    relevant_chunk_keys: list[str]


class EvalSetView(EvalSetSummary):
    source_id: uuid.UUID
    source_name: str
    queries: list[EvalQueryView]


@router.get("")
async def list_eval_sets(session: Session) -> EvalSetList:
    """List the current version of every evaluation set by name."""
    rows = await session.execute(
        select(EvalSet, func.count(EvalQuery.id))
        .join(EvalQuery, EvalQuery.eval_set_id == EvalSet.id)
        .where(~EvalSet.superseded)
        .group_by(EvalSet.id)
        .order_by(EvalSet.name)
    )
    return EvalSetList(
        items=[
            EvalSetSummary(
                id=eval_set.id,
                name=eval_set.name,
                description=eval_set.description,
                query_count=count,
            )
            for eval_set, count in rows
        ]
    )


@router.get("/{eval_set_id}")
async def get_eval_set(eval_set_id: uuid.UUID, session: Session) -> EvalSetView:
    """Show an evaluation set with its queries. Older versions can still be read by their id."""
    row = (
        await session.execute(
            select(EvalSet, Source.name)
            .join(Source, Source.id == EvalSet.source_id)
            .where(EvalSet.id == eval_set_id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(HTTPStatus.NOT_FOUND, "Evaluation set not found")
    eval_set, source_name = row
    queries = (
        await session.scalars(
            select(EvalQuery)
            .where(EvalQuery.eval_set_id == eval_set_id)
            .order_by(EvalQuery.position)
        )
    ).all()
    return EvalSetView(
        id=eval_set.id,
        name=eval_set.name,
        description=eval_set.description,
        query_count=len(queries),
        source_id=eval_set.source_id,
        source_name=source_name,
        queries=[
            EvalQueryView(
                id=query.key,
                query=query.query,
                category=query.category,
                relevant_chunk_keys=query.relevant_chunk_keys,
            )
            for query in queries
        ],
    )
