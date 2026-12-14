import asyncio
import re
import unicodedata
import uuid
from datetime import datetime
from http import HTTPStatus
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile
from starlette.requests import ClientDisconnect

from rankwise.api.requests import Session, limited, too_large
from rankwise.api.uploads import NoUploadSlotError
from rankwise.config import Settings
from rankwise.db.models import Chunk, IngestStage, Source, SourceKind, SourceStatus
from rankwise.ingest.errors import UnusableFileError
from rankwise.ingest.formats import DOCUMENT_SUFFIXES, decode_text, suffix_of
from rankwise.ingest.queue import (
    AdmissionLimits,
    QueueFullError,
    Submission,
    UploadStorageFullError,
    submit_document,
    submit_repository,
)
from rankwise.ingest.repository_uri import InvalidRepositoryUri, parse_repository_uri

router = APIRouter(prefix="/sources", tags=["sources"])

_MAX_JSON_BYTES = 16 * 1024
# Multipart headers and boundaries around a file of the largest allowed size.
_MULTIPART_ALLOWANCE_BYTES = 16 * 1024
_MAX_FILE_NAME_CHARS = 200
_RETRY_AFTER_SECONDS = 60
_UPLOAD_RETRY_AFTER_SECONDS = 5


class RepositorySubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["repo"]
    uri: str


class SubmittedSource(BaseModel):
    id: uuid.UUID
    status: SourceStatus


class SourceView(BaseModel):
    id: uuid.UUID
    kind: SourceKind
    uri: str
    name: str
    commit_sha: str | None
    ingested_at: datetime | None
    status: SourceStatus
    # Why the latest ingestion failed, or what a source that is ready is missing.
    error: str | None
    chunk_count: int
    languages: dict[str, int]


class SourceList(BaseModel):
    items: list[SourceView]


class SourceProgress(BaseModel):
    id: uuid.UUID
    status: SourceStatus
    stage: IngestStage | None
    processed: int
    total: int
    error: str | None
    chunks_by_kind: dict[str, int]


_SUBMISSION_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "application/json": {"schema": RepositorySubmission.model_json_schema()},
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {"file": {"type": "string", "format": "binary"}},
                }
            },
        },
    }
}


# The body is read by hand, because its type depends on the header and its size must be limited
# while it arrives. FastAPI would store an upload of any size before calling the route.
@router.post("", status_code=HTTPStatus.ACCEPTED, openapi_extra=_SUBMISSION_BODY)
async def create_source(request: Request, session: Session) -> SubmittedSource:
    """Queue a Git repository (JSON) or a Markdown, PDF or text file (multipart).

    A repository is identified by its URL and a document by its file name. Submitting either again
    re-ingests it, which changes nothing unless its content changed. Answers 429 while too many
    sources are unfinished or too many documents are being uploaded, and 507 if the stored documents
    take too much space.
    """
    media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    try:
        if media_type == "application/json":
            submission = await _submit_repository(request, session)
        elif media_type == "multipart/form-data":
            # Before the body is read, which is what takes the memory.
            with request.app.state.upload_slots.take():
                submission = await _submit_document(request, session)
                # The file is in memory until then.
                await session.commit()
        else:
            raise HTTPException(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Send application/json or multipart/form-data"
            )
    except NoUploadSlotError:
        raise HTTPException(
            HTTPStatus.TOO_MANY_REQUESTS,
            "Too many documents are being uploaded. Try again later",
            headers={"Retry-After": str(_UPLOAD_RETRY_AFTER_SECONDS)},
        ) from None
    except QueueFullError:
        raise HTTPException(
            HTTPStatus.TOO_MANY_REQUESTS,
            "Too many sources are waiting to be ingested. Try again later",
            headers={"Retry-After": str(_RETRY_AFTER_SECONDS)},
        ) from None
    except UploadStorageFullError:
        raise HTTPException(
            HTTPStatus.INSUFFICIENT_STORAGE, "There is no space left for uploaded documents"
        ) from None
    await session.commit()
    return SubmittedSource(id=submission.id, status=submission.status)


async def _submit_repository(request: Request, session: AsyncSession) -> Submission:
    body = await limited(request, _MAX_JSON_BYTES).body()
    try:
        submission = RepositorySubmission.model_validate_json(body)
        repository = parse_repository_uri(submission.uri)
    except ValidationError as error:
        details = "; ".join(
            f"{'.'.join(map(str, item['loc'])) or 'body'}: {item['msg']}" for item in error.errors()
        )
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY, details) from None
    except InvalidRepositoryUri as error:
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY, str(error)) from None
    return await submit_repository(
        session,
        uri=repository.uri,
        identity=repository.identity,
        name=repository.name,
        limits=_admission_limits(request),
    )


async def _submit_document(request: Request, session: AsyncSession) -> Submission:
    settings: Settings = request.app.state.settings
    try:
        # An upload that stalls would keep its place from the others.
        async with asyncio.timeout(settings.upload_timeout_seconds):
            name, content = await _receive_document(request, settings.max_upload_bytes)
    except TimeoutError:
        raise HTTPException(
            HTTPStatus.REQUEST_TIMEOUT, "The document took too long to arrive"
        ) from None
    except ClientDisconnect:
        # Nobody reads this answer.
        raise HTTPException(HTTPStatus.BAD_REQUEST, "The upload was not finished") from None
    _check_content(name, content)
    return await submit_document(
        session, name=name, content=content, limits=_admission_limits(request)
    )


async def _receive_document(request: Request, max_bytes: int) -> tuple[str, bytes]:
    small_request = limited(request, max_bytes + _MULTIPART_ALLOWANCE_BYTES)
    async with small_request.form(max_files=1, max_fields=1) as form:
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY, "file: a file is required")
        name = _clean_file_name(upload.filename or "")
        content = await upload.read()
    if len(content) > max_bytes:
        raise too_large(max_bytes)
    return name, content


def _admission_limits(request: Request) -> AdmissionLimits:
    settings: Settings = request.app.state.settings
    return AdmissionLimits(settings.max_unfinished_jobs, settings.max_stored_upload_bytes)


def _clean_file_name(raw: str) -> str:
    """Keep the last path component. The name becomes the path in every chunk key."""
    name = unicodedata.normalize("NFC", re.split(r"[/\\]", raw)[-1]).strip()
    if not name.isprintable() or not 0 < len(name) <= _MAX_FILE_NAME_CHARS:
        raise HTTPException(
            HTTPStatus.UNPROCESSABLE_ENTITY,
            f"file: the name must be printable and have 1 to {_MAX_FILE_NAME_CHARS} characters",
        )
    if suffix_of(name) not in DOCUMENT_SUFFIXES:
        raise HTTPException(
            HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
            f"file: the type must be one of {', '.join(sorted(DOCUMENT_SUFFIXES))}",
        )
    return name


def _check_content(name: str, content: bytes) -> None:
    """Reject at once what the worker could never read."""
    if not content:
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY, "file: the file is empty")
    if suffix_of(name) == ".pdf":
        # Readers accept some bytes before the header.
        if b"%PDF-" not in content[:1024]:
            raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY, "file: the file is not a PDF")
        return
    try:
        decode_text(content)
    except UnusableFileError as error:
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY, f"file: {error}") from None


@router.get("")
async def list_sources(session: Session) -> SourceList:
    """List all sources, newest first."""
    sources = (
        await session.scalars(select(Source).order_by(Source.created_at.desc(), Source.id))
    ).all()
    counts = await _count_by_language(session, None)
    return SourceList(items=[_view(source, counts.get(source.id, {})) for source in sources])


@router.get("/{source_id}")
async def get_source(source_id: uuid.UUID, session: Session) -> SourceView:
    source = await _find(session, source_id)
    counts = await _count_by_language(session, source_id)
    return _view(source, counts.get(source_id, {}))


@router.get("/{source_id}/status")
async def get_source_status(source_id: uuid.UUID, session: Session) -> SourceProgress:
    """Report the progress of the latest ingestion. The chunk counts are those stored now."""
    source = await _find(session, source_id)
    rows = await session.execute(
        select(Chunk.kind, func.count())
        .where(Chunk.source_id == source_id)
        .group_by(Chunk.kind)
        .order_by(Chunk.kind)
    )
    return SourceProgress(
        id=source.id,
        status=source.status,
        stage=source.stage,
        processed=source.processed,
        total=source.total,
        error=source.error,
        chunks_by_kind={kind.value: count for kind, count in rows},
    )


async def _find(session: AsyncSession, source_id: uuid.UUID) -> Source:
    source = await session.get(Source, source_id)
    if source is None:
        raise HTTPException(HTTPStatus.NOT_FOUND, "Source not found")
    return source


type _LanguageCounts = dict[str | None, int]


async def _count_by_language(
    session: AsyncSession, source_id: uuid.UUID | None
) -> dict[uuid.UUID, _LanguageCounts]:
    statement = (
        select(Chunk.source_id, Chunk.lang, func.count())
        .group_by(Chunk.source_id, Chunk.lang)
        .order_by(Chunk.lang)
    )
    if source_id is not None:
        statement = statement.where(Chunk.source_id == source_id)
    counts: dict[uuid.UUID, _LanguageCounts] = {}
    for owner, lang, count in await session.execute(statement):
        counts.setdefault(owner, {})[lang] = count
    return counts


def _view(source: Source, counts: _LanguageCounts) -> SourceView:
    return SourceView(
        id=source.id,
        kind=source.kind,
        uri=source.uri,
        name=source.name,
        commit_sha=source.commit_sha,
        ingested_at=source.ingested_at,
        status=source.status,
        error=source.error,
        chunk_count=sum(counts.values()),
        languages={lang: count for lang, count in counts.items() if lang is not None},
    )
