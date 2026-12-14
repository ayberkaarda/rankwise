"""Turn one claimed source into embedded chunks: fetch, parse, embed, store."""

import asyncio
import hashlib
import json
import logging
import threading
import time
from collections import Counter, deque
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict, dataclass
from importlib.metadata import version
from typing import Any

from rankwise import telemetry
from rankwise.config import Settings
from rankwise.db.models import IngestStage, SourceKind
from rankwise.embedding import Embedder, FloatArray
from rankwise.embedding.artifacts import MODEL_REVISION
from rankwise.ingest.chunk import ChunkDraft
from rankwise.ingest.demo import DEMO_URI, read_corpus
from rankwise.ingest.errors import IngestError, InterruptedFileError, UnusableFileError
from rankwise.ingest.formats import ChunkingOptions
from rankwise.ingest.git import FetchLimits, GitFetcher, Remote, SourceFile, resolve_remote
from rankwise.ingest.isolation import IsolatedChunker
from rankwise.ingest.queue import Claim, ClaimLostError, JobQueue

logger = logging.getLogger(__name__)

CHUNK_STRATEGY = "default"
# Increase it whenever the same input would give other chunks, so that sources are re-ingested. A
# test compares the chunks of the demo corpus with the ones that this version is known to produce.
CHUNKER_VERSION = 2
# Their releases change what is parsed, and how.
_PARSER_PACKAGES = (
    "pypdf",
    "tree-sitter",
    "tree-sitter-go",
    "tree-sitter-java",
    "tree-sitter-python",
    "tree-sitter-typescript",
)

_EMBED_BATCH = 32
_PARSE_REPORT_SECONDS = 1.0
# How often one file is tried, and how many more tries all files of a source get together. Without
# the second limit, a repository could buy a timeout for each of its files several times over.
_PARSE_ATTEMPTS = 3
_MAX_PARSE_RETRIES = 20

_INTERNAL_ERROR = "Ingestion failed because of an internal error"


@dataclass(frozen=True, slots=True)
class _Content:
    """What a source holds right now. `files` is None if the stored chunks are still current."""

    fingerprint: str
    commit_sha: str | None
    files: list[SourceFile] | None


def fingerprint(revision: str, settings: Settings) -> str:
    """Identify what the chunks of a source depend on: its content, the settings and this code."""
    outcome = {
        "options": asdict(_chunking_options(settings)),
        "fetch": asdict(_fetch_limits(settings)) | {"timeout_seconds": None},
        "chunker": CHUNKER_VERSION,
        "parsers": {package: version(package) for package in _PARSER_PACKAGES},
        "model": MODEL_REVISION,
    }
    digest = hashlib.sha256(json.dumps(outcome, sort_keys=True).encode()).hexdigest()
    return f"{revision}:{digest}"


def _chunking_options(settings: Settings) -> ChunkingOptions:
    return ChunkingOptions(
        max_chars=settings.chunk_max_chars,
        overlap=settings.chunk_overlap,
        max_pdf_pages=settings.max_pdf_pages,
        max_chunks=settings.max_source_chunks,
        max_output_bytes=settings.max_source_bytes,
    )


def _fetch_limits(settings: Settings) -> FetchLimits:
    return FetchLimits(
        timeout_seconds=settings.fetch_timeout_seconds,
        max_download_bytes=settings.max_repo_bytes,
        max_files=settings.max_repo_files,
        max_total_bytes=settings.max_repo_text_bytes,
        max_file_bytes=settings.max_repo_file_bytes,
    )


class Pipeline:
    def __init__(
        self,
        settings: Settings,
        queue: JobQueue,
        embedder: Embedder,
        resolve: Callable[[str], Remote] = resolve_remote,
    ) -> None:
        self._settings = settings
        self._queue = queue
        self._embedder = embedder
        self._fetcher = GitFetcher(_fetch_limits(settings), resolve)
        self._options = _chunking_options(settings)

    async def run(self, claim: Claim) -> None:
        """Ingest a source and record the outcome. Raises only if the database is unreachable."""
        started = time.monotonic()
        heartbeat = asyncio.create_task(self._keep_lease(claim))
        with telemetry.observe_ingestion(claim.source_id, claim.kind) as run:
            try:
                failure = await self._attempt(claim, run)
                if failure is None:
                    seconds = time.monotonic() - started
                    logger.info("source %s is ready after %.1f s", claim.source_id, seconds)
                else:
                    await self._queue.fail(claim, failure)
            except ClaimLostError:
                run.outcome = "superseded"
                logger.info("source %s was taken over, this result is dropped", claim.source_id)
            except asyncio.CancelledError:
                run.outcome = "interrupted"
                with suppress(ClaimLostError):
                    await self._queue.release(claim)
                raise
            finally:
                heartbeat.cancel()

    async def _attempt(self, claim: Claim, run: telemetry.IngestRun) -> str | None:
        """Return None on success, or the message for the user."""
        run.outcome = "failed"
        try:
            async with asyncio.timeout(self._settings.job_timeout_seconds):
                run.outcome = await self._ingest(claim)
        except ClaimLostError:
            raise
        except IngestError as error:
            logger.warning("ingesting %s failed: %s", claim.source_id, error)
            return str(error)
        except TimeoutError:
            run.outcome = "timeout"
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

    async def _ingest(self, claim: Claim) -> str:
        """Return how it ended, for the metrics."""
        with telemetry.observe_ingest_stage("fetch"):
            content = await self._load(claim)
        if content.files is None:
            logger.info("source %s has not changed", claim.source_id)
            await self._queue.confirm(claim)
            return "unchanged"
        with telemetry.observe_ingest_stage("parse"):
            drafts, interrupted = await self._parse(claim, content.files)
        if not drafts:
            raise IngestError(
                "The files took too long to process"
                if interrupted
                else "The source contains no text to index"
            )
        with telemetry.observe_ingest_stage("embed"):
            vectors = await self._embed(claim, drafts)
        with telemetry.observe_ingest_stage("store"):
            await self._queue.report_progress(claim, IngestStage.STORE, 0, len(drafts))
            await self._queue.replace_chunks(
                claim,
                strategy=CHUNK_STRATEGY,
                rows=[
                    _chunk_row(claim, draft, vector)
                    for draft, vector in zip(drafts, vectors, strict=True)
                ],
                commit_sha=content.commit_sha,
                # An incomplete revision must not count as done when it is submitted again.
                fingerprint=None if interrupted else content.fingerprint,
                warning=_interruption_warning(interrupted) if interrupted else None,
            )
        telemetry.count_chunks(Counter(str(draft.kind) for draft in drafts))
        return "incomplete" if interrupted else "ready"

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
        current = fingerprint(revision, self._settings)
        return _Content(current, commit_sha, None if current == claim.fingerprint else files)

    async def _parse(self, claim: Claim, files: list[SourceFile]) -> tuple[list[ChunkDraft], int]:
        """Return the chunks and the number of files that were given up without a verdict."""
        total = len(files)
        waiting = deque((file, 1) for file in files)
        # From here on, each content is freed once it is chunked.
        files.clear()
        drafts: dict[str, ChunkDraft] = {}
        skipped: Counter[str] = Counter()
        size = retries = interrupted = 0
        reported = float("-inf")
        with IsolatedChunker(self._options, self._settings.parse_timeout_seconds) as chunker:
            while waiting:
                if time.monotonic() - reported >= _PARSE_REPORT_SECONDS:
                    await self._queue.report_progress(
                        claim, IngestStage.PARSE, total - len(waiting), total
                    )
                    reported = time.monotonic()
                file, attempt = waiting.popleft()
                try:
                    found = await asyncio.to_thread(chunker.chunk, file.path, file.content)
                except InterruptedFileError as error:
                    if attempt < _PARSE_ATTEMPTS and retries < _MAX_PARSE_RETRIES:
                        retries += 1
                        # After the others, when the machine may be less busy.
                        waiting.append((file, attempt + 1))
                        continue
                    if claim.kind is SourceKind.DOC:
                        raise
                    logger.warning("source %s: gave up on a file: %s", claim.source_id, error)
                    interrupted += 1
                    continue
                except UnusableFileError as error:
                    if claim.kind is SourceKind.DOC:
                        raise
                    logger.debug("source %s: skipped a file: %s", claim.source_id, error)
                    skipped[str(error)] += 1
                    continue
                skipped["A symbol or section is too large"] += found.oversized
                size += found.size_bytes
                for draft in found.chunks:
                    # Only a `#` in a file name can make the keys of two files equal.
                    if drafts.setdefault(draft.key, draft) is not draft:
                        skipped["The key is taken by another file"] += 1
                if len(drafts) > self._settings.max_source_chunks:
                    raise IngestError(
                        f"The source has more than {self._settings.max_source_chunks} chunks"
                    )
                if size > self._settings.max_source_bytes:
                    raise IngestError("The source has too much text to index")
        await self._queue.report_progress(claim, IngestStage.PARSE, total, total)
        logger.info(
            "source %s: %d chunks from %d files, skipped: %s, interrupted: %d",
            claim.source_id,
            len(drafts),
            total,
            dict(+skipped) or "none",
            interrupted,
        )
        return list(drafts.values()), interrupted

    async def _embed(self, claim: Claim, drafts: list[ChunkDraft]) -> list[FloatArray]:
        # Texts of similar length share a batch, which avoids most of the padding.
        order = sorted(range(len(drafts)), key=lambda index: len(drafts[index].text))
        vectors: dict[int, FloatArray] = {}
        for start in range(0, len(order), _EMBED_BATCH):
            await self._queue.report_progress(claim, IngestStage.EMBED, start, len(order))
            batch = order[start : start + _EMBED_BATCH]
            rows = await asyncio.to_thread(
                self._embedder.embed_documents,
                [f"{drafts[index].context_header}\n{drafts[index].text}" for index in batch],
            )
            vectors.update(zip(batch, rows, strict=True))
        return [vectors[index] for index in range(len(drafts))]


def _interruption_warning(count: int) -> str:
    files = "1 file" if count == 1 else f"{count} files"
    return f"{files} could not be processed in time. Submit the source again to retry"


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
