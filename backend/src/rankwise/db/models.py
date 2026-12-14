from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    MetaData,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from rankwise.embedding.artifacts import EMBEDDING_DIMENSIONS

# The Alembic head that these models describe. Every new migration must update it.
SCHEMA_REVISION = "0001"


class SourceKind(StrEnum):
    DOC = "doc"
    REPO = "repo"


class SourceStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"


class IngestStage(StrEnum):
    FETCH = "fetch"
    PARSE = "parse"
    EMBED = "embed"
    STORE = "store"


class ChunkKind(StrEnum):
    FUNCTION = "function"
    CLASS = "class"
    METHOD = "method"
    SECTION = "section"
    PARAGRAPH = "paragraph"


class ExperimentStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class Metric(StrEnum):
    RECALL = "recall"
    MRR = "mrr"
    NDCG = "ndcg"
    LATENCY_P50_MS = "latency_p50_ms"
    LATENCY_P95_MS = "latency_p95_ms"


def _text_enum(enum_type: type[StrEnum], name: str) -> Enum:
    """Store the enum value as text guarded by a CHECK, which is easier to change than a PG enum."""
    return Enum(
        enum_type,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda members: [member.value for member in members],
    )


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {  # noqa: RUF012 - read by SQLAlchemy, not an instance default
        str: Text,
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        list[str]: ARRAY(Text),
    }


class Source(Base):
    """A document or repository, together with the state of its latest ingestion."""

    __tablename__ = "source"
    __table_args__ = (
        CheckConstraint("processed >= 0 AND total >= 0 AND processed <= total", name="progress"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    kind: Mapped[SourceKind] = mapped_column(_text_enum(SourceKind, "kind"))
    uri: Mapped[str]
    name: Mapped[str]
    commit_sha: Mapped[str | None]
    status: Mapped[SourceStatus] = mapped_column(
        _text_enum(SourceStatus, "status"), server_default=SourceStatus.QUEUED.value
    )
    stage: Mapped[IngestStage | None] = mapped_column(_text_enum(IngestStage, "stage"))
    processed: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    total: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    ingested_at: Mapped[datetime | None]


class Chunk(Base):
    __tablename__ = "chunk"
    __table_args__ = (
        UniqueConstraint("source_id", "chunk_strategy", "chunk_key"),
        CheckConstraint("start_line >= 1 AND end_line >= start_line", name="line_range"),
        Index("ix_chunk_tsv", "tsv", postgresql_using="gin"),
        Index(
            "ix_chunk_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source.id", ondelete="CASCADE"))
    chunk_strategy: Mapped[str]
    chunk_key: Mapped[str]
    path: Mapped[str]
    lang: Mapped[str | None]
    symbol: Mapped[str | None]
    kind: Mapped[ChunkKind] = mapped_column(_text_enum(ChunkKind, "kind"))
    start_line: Mapped[int]
    end_line: Mapped[int]
    text: Mapped[str]
    context_header: Mapped[str] = mapped_column(server_default="")
    tsv: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('english'::regconfig, context_header), 'A') || "
            "setweight(to_tsvector('english'::regconfig, text), 'B')",
            persisted=True,
        ),
        # Large and only useful inside PostgreSQL.
        deferred=True,
    )
    embedding: Mapped[Any] = mapped_column(Vector(EMBEDDING_DIMENSIONS), deferred=True)


class EvalSet(Base):
    __tablename__ = "eval_set"
    __table_args__ = (UniqueConstraint("name"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str]
    description: Mapped[str] = mapped_column(server_default="")


class EvalQuery(Base):
    __tablename__ = "eval_query"
    __table_args__ = (
        UniqueConstraint("eval_set_id", "position"),
        # Target of the composite foreign key in ExperimentQueryResult.
        UniqueConstraint("id", "eval_set_id"),
        # One key per line: a line without visible characters is a null or blank key.
        CheckConstraint(
            "cardinality(relevant_chunk_keys) > 0 "
            "AND array_to_string(relevant_chunk_keys, chr(10), '') !~ '(^|\\n)\\s*(\\n|$)'",
            name="has_relevant_keys",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    eval_set_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("eval_set.id", ondelete="CASCADE"))
    position: Mapped[int]
    query: Mapped[str]
    category: Mapped[str]
    relevant_chunk_keys: Mapped[list[str]]


class Experiment(Base):
    """A run of one evaluation set over several variants; `config` holds the variant list."""

    __tablename__ = "experiment"
    __table_args__ = (
        CheckConstraint(
            "progress_done >= 0 AND progress_total >= 0 AND progress_done <= progress_total",
            name="progress",
        ),
        # Target of the composite foreign key in ExperimentQueryResult.
        UniqueConstraint("id", "eval_set_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str]
    # Deleting an evaluation set must not erase measurements made with it.
    eval_set_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("eval_set.id", ondelete="RESTRICT"))
    config: Mapped[dict[str, Any]]
    status: Mapped[ExperimentStatus] = mapped_column(
        _text_enum(ExperimentStatus, "status"), server_default=ExperimentStatus.QUEUED.value
    )
    progress_done: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    progress_total: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ExperimentResult(Base):
    """One aggregate number per variant. `k` is the cutoff, and is null for latency."""

    __tablename__ = "experiment_result"
    __table_args__ = (
        UniqueConstraint(
            "experiment_id", "variant_label", "metric", "k", postgresql_nulls_not_distinct=True
        ),
        CheckConstraint(
            "CASE WHEN metric IN ('recall', 'mrr', 'ndcg') THEN k IS NOT NULL AND k >= 1 "
            "ELSE k IS NULL END",
            name="cutoff",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    experiment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("experiment.id", ondelete="CASCADE")
    )
    variant_label: Mapped[str]
    metric: Mapped[Metric] = mapped_column(_text_enum(Metric, "metric"))
    k: Mapped[int | None]
    value: Mapped[float] = mapped_column(Float)


class ExperimentQueryResult(Base):
    """Metrics and latency of one query under one variant; the aggregates derive from these."""

    __tablename__ = "experiment_query_result"
    __table_args__ = (
        # Sharing eval_set_id, the two keys admit only queries of the experiment's own set.
        ForeignKeyConstraint(
            ["experiment_id", "eval_set_id"],
            ["experiment.id", "experiment.eval_set_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["eval_query_id", "eval_set_id"],
            ["eval_query.id", "eval_query.eval_set_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("first_relevant_rank >= 1", name="first_relevant_rank"),
        CheckConstraint("latency_ms >= 0", name="latency"),
    )

    experiment_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    variant_label: Mapped[str] = mapped_column(primary_key=True)
    eval_query_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    eval_set_id: Mapped[uuid.UUID]
    recall_at_5: Mapped[float] = mapped_column(Float)
    recall_at_10: Mapped[float] = mapped_column(Float)
    mrr_at_10: Mapped[float] = mapped_column(Float)
    ndcg_at_10: Mapped[float] = mapped_column(Float)
    first_relevant_rank: Mapped[int | None]
    latency_ms: Mapped[float] = mapped_column(Float)
