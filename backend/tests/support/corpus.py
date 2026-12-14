from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine

from rankwise.db.models import Chunk, ChunkKind, Source, SourceKind, SourceStatus
from rankwise.db.session import create_session_factory
from rankwise.embedding import Embedder
from tests.support.hash_embedder import HashEmbedder


@dataclass(frozen=True)
class Passage:
    key: str
    text: str
    header: str = ""


async def add_source(
    engine: AsyncEngine,
    passages: Sequence[Passage],
    *,
    name: str = "repo",
    status: SourceStatus = SourceStatus.READY,
    embedder: Embedder | None = None,
) -> Source:
    """Store a source with one chunk per passage, embedded with the test embedder by default."""
    embedder = embedder or HashEmbedder()
    async with create_session_factory(engine)() as session:
        source = Source(
            kind=SourceKind.REPO, uri=f"https://example.com/{name}.git", name=name, status=status
        )
        session.add(source)
        await session.flush()
        vectors = embedder.embed_documents([f"{p.header} {p.text}" for p in passages])
        session.add_all(
            Chunk(
                source_id=source.id,
                chunk_strategy="default",
                chunk_key=passage.key,
                path=passage.key.partition("#")[0],
                lang="python",
                symbol=passage.key.partition("#")[2] or None,
                kind=ChunkKind.FUNCTION,
                start_line=1,
                end_line=passage.text.count("\n") + 1,
                text=passage.text,
                context_header=passage.header,
                embedding=vector,
            )
            for passage, vector in zip(passages, vectors, strict=True)
        )
        await session.commit()
        return source
