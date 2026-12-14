"""What the numbers of an experiment depend on, besides its evaluation set and variants."""

import hashlib
import os
import platform
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from rankwise import __version__
from rankwise.config import Settings
from rankwise.embedding.artifacts import MODEL_REPOSITORY, MODEL_REVISION
from rankwise.evaluation.queue import Plan
from rankwise.evaluation.variants import RESULTS
from rankwise.ingest.pipeline import CHUNK_STRATEGY, CHUNKER_VERSION

_PACKAGE = Path(__file__).parents[1]


async def describe_run(
    engine: AsyncEngine, settings: Settings, plan: Plan, timing_passes: int
) -> dict[str, Any]:
    """Describe the run. The caller has checked that the settings are those of the stored chunks."""
    async with engine.connect() as connection:
        database = (
            await connection.execute(
                text(
                    "SELECT current_setting('server_version') AS postgresql, "
                    "(SELECT extversion FROM pg_extension WHERE extname = 'vector') AS pgvector, "
                    "(SELECT count(*) FROM chunk WHERE source_id = :source_id) AS chunk_count"
                ),
                {"source_id": plan.source.id},
            )
        ).one()
    return {
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "eval_set_sha256": plan.eval_set_sha256,
        "source": {
            "uri": plan.source.uri,
            "commit_sha": plan.source.commit_sha,
            "fingerprint": plan.source.fingerprint,
            "ingested_at": plan.source.ingested_at and plan.source.ingested_at.isoformat(),
            "chunk_count": database.chunk_count,
        },
        "chunking": {
            "strategy": CHUNK_STRATEGY,
            "version": CHUNKER_VERSION,
            "max_chars": settings.chunk_max_chars,
            "overlap": settings.chunk_overlap,
        },
        "embedding_model": {
            "repository": MODEL_REPOSITORY,
            "revision": MODEL_REVISION,
            "onnxruntime": version("onnxruntime"),
        },
        "code": {"version": __version__, "sha256": code_digest()},
        "database": {"postgresql": database.postgresql, "pgvector": database.pgvector},
        "machine": {"cpu": _cpu_name(), "logical_cpus": os.cpu_count()},
        "procedure": {"results": RESULTS, "quality_passes": 1, "timing_passes": timing_passes},
    }


def code_digest() -> str:
    """Identify the installed code. The version number alone does not change with every commit."""
    digest = hashlib.sha256()
    for path in sorted(_PACKAGE.rglob("*.py"), key=lambda path: path.relative_to(_PACKAGE).parts):
        # Git may have changed the line endings.
        content = path.read_bytes().replace(b"\r\n", b"\n")
        name = path.relative_to(_PACKAGE).as_posix()
        digest.update(f"{name}\0{hashlib.sha256(content).hexdigest()}\n".encode())
    return digest.hexdigest()


def _cpu_name() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.partition(":")[2].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()
