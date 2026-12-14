"""Turn one claimed source into embedded chunks: fetch, parse, embed, store."""

import asyncio
import logging
import threading
import time
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from rankwise.config import Settings
from rankwise.db.models import IngestStage, SourceKind
from rankwise.embedding import Embedder, FloatArray
from rankwise.embedding.artifacts import MODEL_REVISION
from rankwise.ingest.chunk import ChunkDraft
from rankwise.ingest.demo import DEMO_URI, read_corpus
from rankwise.ingest.errors import IngestError, UnusableFileError
from rankwise.ingest.formats import ChunkingOptions
from rankwise.ingest.git import FetchLimits, GitFetcher, SourceFile
from rankwise.ingest.isolation import IsolatedChunker
from rankwise.ingest.queue import Claim, ClaimLostError, JobQueue

logger = logging.getLogger(__name__)

CHUNK_STRATEGY = "default"
# Increase it whenever the same input would give other chunks, so that sources are re-ingested.
_CHUNKER_VERSION = 1

_EMBED_BATCH = 32
_PARSE_REPORT_SECONDS = 1.0
# PostgreSQL refuses index entries over 2704 bytes and tsvectors over 1 MiB. Real symbols are far
# below both limits; only generated or hostile files are not.
_MAX_KEY_BYTES = 2000
_MAX_CHUNK_CHARS = 100_000

_INTERNAL_ERROR = "Ingestion failed because of an internal error"


@dataclass(frozen=True, slots=True)
class _Content:
    """What a source holds right now. `files` is None if the stored chunks are still current."""

    fingerprint: str
    commit_sha: str | None
    files: list[SourceFile] | None


class Pipeline:
    def __init__(
        self,
        settings: Settings,
        queue: JobQueue,
        embedder: Embedder,
        fetcher: GitFetcher | None = None,
    ) -> None:
        self._settings = settings
        self._queue = queue
        self._embedder = embedder
        self._fetcher = fetcher or GitFetcher(
            FetchLimits(
                timeout_seconds=settings.fetch_timeout_seconds,
                max_download_bytes=settings.max_repo_bytes,
                max_files=settings.max_repo_files,
                max_total_bytes=settings.max_repo_text_bytes,
                max_file_bytes=settings.max_repo_file_bytes,
            )
        )
        self._options = ChunkingOptions(
            max_chars=settings.chunk_max_chars,
            overlap=settings.chunk_overlap,
            max_pdf_pages=settings.max_pdf_pages,
        )

    async def run(self, claim: Claim) -> None:
        """Ingest a source and record the outcome. Raises only if the database is unreachable."""
        started = time.monotonic()
        heartbeat = asyncio.create_task(self._keep_lease(claim))
        try:
            failure = await self._attempt(claim)
            if failure is None:
                logger.info("%s is ready after %.1f s", claim.name, time.monotonic() - started)
            else:
                await self._queue.fail(claim, failure)
        except ClaimLostError:
            logger.info("source %s was taken over, this result is dropped", claim.source_id)
        except asyncio.CancelledError:
            with suppress(ClaimLostError):
                await self._queue.release(claim)
            raise
        finally:
            heartbeat.cancel()

    async def _attempt(self, claim: Claim) -> str | None:
        """Return None on success, or the message for the user."""
        try:
            async with asyncio.timeout(self._settings.job_timeout_seconds):
                await self._ingest(claim)
        except ClaimLostError:
            raise
        except IngestError as error:
            logger.warning("ingesting %s failed: %s", claim.source_id, error)
            return str(error)
        except TimeoutError:
            logger.warning("ingesting %s exceeded the time limit", claim.source_id)
            return "Ingestion took too long"
        except Exception:
            logger.exception("ingesting %s failed", claim.source_id)
            return _INTERNAL_ERROR
        return None

    async def _keep_lease(self, claim: Claim) -> None:
        while True:
            await asyncio.sleep(self._settings.worker_lease_seconds / 3)
            try:
                await self._queue.extend_lease(claim)
            except ClaimLostError:
                return
            except Exception:
                logger.warning("could not extend the lease of %s", claim.source_id, exc_info=True)

    async def _ingest(self, claim: Claim) -> None:
        content = await self._load(claim)
        if content.files is None:
            logger.info("%s has not changed", claim.name)
            await self._queue.confirm(claim)
            return
        drafts = await self._parse(claim, content.files)
        if not drafts:
            raise IngestError("The source contains no text to index")
        vectors = await self._embed(claim, drafts)
        await self._queue.report_progress(claim, IngestStage.STORE, 0, len(drafts))
        await self._queue.replace_chunks(
            claim,
            strategy=CHUNK_STRATEGY,
            rows=[
                _chunk_row(claim, draft, vector)
                for draft, vector in zip(drafts, vectors, strict=True)
            ],
            commit_sha=content.commit_sha,
            fingerprint=content.fingerprint,
        )

    async def _load(self, claim: Claim) -> _Content:
        if claim.kind is SourceKind.DOC:
            sha256, data = await self._queue.read_document(claim)
            return self._content(claim, sha256, None, [SourceFile(claim.name, data)])
        if claim.uri == DEMO_URI:
            digest, files = await asyncio.to_thread(read_corpus, self._settings.demo_corpus_dir)
            return self._content(claim, digest, None, files)

        cancelled = threading.Event()
        try:
            return await asyncio.to_thread(self._fetch, claim, cancelled)
        finally:
            # Ends the thread early if this task was cancelled or ran out of time.
            cancelled.set()

    def _fetch(self, claim: Claim, cancelled: threading.Event) -> _Content:
        with self._fetcher.open(claim.uri, cancelled) as repository:
            commit_sha = repository.resolve_head()
            unchanged = self._content(claim, commit_sha, commit_sha, [])
            if unchanged.files is None:
                return unchanged
            repository.fetch(commit_sha)
            return self._content(claim, commit_sha, commit_sha, repository.read_files(commit_sha))

    def _content(
        self, claim: Claim, revision: str, commit_sha: str | None, files: list[SourceFile]
    ) -> _Content:
        fingerprint = (
            f"{revision} chunker={_CHUNKER_VERSION} max_chars={self._options.max_chars} "
            f"overlap={self._options.overlap} model={MODEL_REVISION}"
        )
        return _Content(
            fingerprint, commit_sha, None if fingerprint == claim.fingerprint else files
        )

    async def _parse(self, claim: Claim, files: list[SourceFile]) -> list[ChunkDraft]:
        drafts: dict[str, ChunkDraft] = {}
        skipped: Counter[str] = Counter()
        reported = float("-inf")
        with IsolatedChunker(self._options, self._settings.parse_timeout_seconds) as chunker:
            for position, file in enumerate(files):
                if time.monotonic() - reported >= _PARSE_REPORT_SECONDS:
                    await self._queue.report_progress(
                        claim, IngestStage.PARSE, position, len(files)
                    )
                    reported = time.monotonic()
                try:
                    found = await asyncio.to_thread(chunker.chunk, file.path, file.content)
                except UnusableFileError as error:
                    if claim.kind is SourceKind.DOC:
                        raise
                    logger.info("%s: skipped %r: %s", claim.name, file.path, error)
                    skipped[str(error)] += 1
                    continue
                for draft in found:
                    if _is_storable(draft):
                        drafts.setdefault(draft.key, draft)
                    else:
                        skipped["A symbol or heading is too large"] += 1
                if len(drafts) > self._settings.max_source_chunks:
                    raise IngestError(
                        f"The source has more than {self._settings.max_source_chunks} chunks"
                    )
        await self._queue.report_progress(claim, IngestStage.PARSE, len(files), len(files))
        logger.info(
            "%s: %d chunks from %d files, skipped: %s",
            claim.name,
            len(drafts),
            len(files),
            dict(skipped) or "none",
        )
        return list(drafts.values())

    async def _embed(self, claim: Claim, drafts: list[ChunkDraft]) -> list[FloatArray]:
        texts = [f"{draft.context_header}\n{draft.text}" for draft in drafts]
        # Texts of similar length share a batch, which avoids most of the padding.
        order = sorted(range(len(texts)), key=lambda index: len(texts[index]))
        vectors: dict[int, FloatArray] = {}
        for start in range(0, len(order), _EMBED_BATCH):
            await self._queue.report_progress(claim, IngestStage.EMBED, start, len(order))
            batch = order[start : start + _EMBED_BATCH]
            rows = await asyncio.to_thread(
                self._embedder.embed_documents, [texts[index] for index in batch]
            )
            vectors.update(zip(batch, rows, strict=True))
        return [vectors[index] for index in range(len(texts))]


def _is_storable(draft: ChunkDraft) -> bool:
    return len(draft.key.encode()) <= _MAX_KEY_BYTES and len(draft.text) <= _MAX_CHUNK_CHARS


def _chunk_row(claim: Claim, draft: ChunkDraft, vector: FloatArray) -> dict[str, Any]:
    return {
        "source_id": claim.source_id,
        "chunk_strategy": CHUNK_STRATEGY,
        "chunk_key": draft.key,
        "path": draft.path,
        "lang": draft.lang,
        "symbol": draft.symbol,
        "kind": draft.kind,
        "start_line": draft.start_line,
        "end_line": draft.end_line,
        "text": draft.text,
        "context_header": draft.context_header,
        "embedding": vector,
    }
