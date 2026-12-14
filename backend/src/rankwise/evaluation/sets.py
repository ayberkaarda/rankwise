"""Store golden sets. A stored set never changes, because experiments were measured with it."""

import hashlib
import json
import uuid
from dataclasses import asdict, dataclass

from sqlalchemy import func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from rankwise.db.models import EvalQuery, EvalSet, Source
from rankwise.evaluation.golden import GoldenSet, GoldenSetError
from rankwise.ingest.demo import DEMO_NAME, DEMO_URI
from rankwise.search.query import validate_query

# Imports take turns on this lock, so that two of them cannot both add the same version.
_IMPORT_LOCK = 0x72616E6B676F6C64


class SourceNameError(LookupError):
    """The selector does not identify one source."""


@dataclass(frozen=True, slots=True)
class ImportedSet:
    id: uuid.UUID
    created: bool


async def find_source(session: AsyncSession, selector: str) -> uuid.UUID:
    """Prefer a source ID or exact address to a display name."""
    try:
        source_id = uuid.UUID(selector)
    except ValueError:
        pass
    else:
        if await session.get(Source, source_id) is not None:
            return source_id

    address_matches = or_(Source.uri == selector, Source.identity == selector)
    by_address = (await session.scalars(select(Source.id).where(address_matches).limit(2))).all()
    if len(by_address) > 1:
        raise SourceNameError(f"more than one source has address {selector!r}; use a source ID")
    if by_address:
        return by_address[0]
    if selector == DEMO_URI:
        raise SourceNameError(f"the bundled source {DEMO_URI!r} is missing")

    by_name = (await session.scalars(select(Source).where(Source.name == selector).limit(2))).all()
    if not by_name:
        raise SourceNameError(f"there is no source named {selector!r} or with that ID or address")
    if len(by_name) > 1:
        raise SourceNameError(f"more than one source is named {selector!r}; use its ID or address")
    chosen = by_name[0]
    if selector == DEMO_NAME and chosen.uri != DEMO_URI:
        raise SourceNameError(f"the bundled source {DEMO_URI!r} is missing; use an ID or address")
    return chosen.id


async def import_golden(
    session: AsyncSession, golden: GoldenSet, source_id: uuid.UUID
) -> ImportedSet:
    """Store the set unless its current version is the same.

    Another version with the same name is kept for the experiments that used it, but no longer
    offered for new ones. The relevant keys are not looked up here, because the source may still be
    waiting for its ingestion. Every experiment checks them before it starts.
    """
    for query in golden.queries:
        try:
            validate_query(query.query)
        except ValueError as error:
            raise GoldenSetError(f"query {query.id!r} cannot be searched for: {error}") from error
    await session.execute(select(func.pg_advisory_xact_lock(_IMPORT_LOCK)))
    sha256 = hashlib.sha256(json.dumps(asdict(golden), sort_keys=True).encode()).hexdigest()
    current = (
        await session.execute(
            select(EvalSet.id, EvalSet.sha256, EvalSet.source_id).where(
                EvalSet.name == golden.name, ~EvalSet.superseded
            )
        )
    ).one_or_none()
    if current is not None:
        if (current.sha256, current.source_id) == (sha256, source_id):
            return ImportedSet(current.id, created=False)
        await session.execute(
            update(EvalSet).where(EvalSet.id == current.id).values(superseded=True)
        )
    set_id = uuid.uuid4()
    await session.execute(
        insert(EvalSet).values(
            id=set_id,
            source_id=source_id,
            name=golden.name,
            description=golden.description,
            sha256=sha256,
        )
    )
    await session.execute(
        insert(EvalQuery),
        [
            {
                "id": uuid.uuid4(),
                "eval_set_id": set_id,
                "position": position,
                "key": query.id,
                "query": query.query,
                "category": query.category,
                "relevant_chunk_keys": list(query.relevant_chunk_keys),
            }
            for position, query in enumerate(golden.queries, start=1)
        ],
    )
    return ImportedSet(set_id, created=True)
