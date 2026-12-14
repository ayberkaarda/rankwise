"""initial schema

Revision ID: 0001
Revises:
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "eval_set",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_eval_set")),
        sa.UniqueConstraint("name", name=op.f("uq_eval_set_name")),
    )
    op.create_table(
        "source",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "doc", "repo", name="kind", native_enum=False, create_constraint=True, length=32
            ),
            nullable=False,
        ),
        sa.Column("uri", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("commit_sha", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "queued",
                "running",
                "ready",
                "failed",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="queued",
            nullable=False,
        ),
        sa.Column(
            "stage",
            sa.Enum(
                "fetch",
                "parse",
                "embed",
                "store",
                name="stage",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("processed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("total", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "processed >= 0 AND total >= 0 AND processed <= total", name=op.f("ck_source_progress")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source")),
    )
    op.create_table(
        "chunk",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("chunk_strategy", sa.Text(), nullable=False),
        sa.Column("chunk_key", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("lang", sa.Text(), nullable=True),
        sa.Column("symbol", sa.Text(), nullable=True),
        sa.Column(
            "kind",
            sa.Enum(
                "function",
                "class",
                "method",
                "section",
                "paragraph",
                name="kind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("context_header", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "tsv",
            postgresql.TSVECTOR(),
            sa.Computed(
                "setweight(to_tsvector('english'::regconfig, context_header), 'A') || "
                "setweight(to_tsvector('english'::regconfig, text), 'B')",
                persisted=True,
            ),
            nullable=False,
        ),
        sa.Column("embedding", Vector(384), nullable=False),
        sa.CheckConstraint(
            "start_line >= 1 AND end_line >= start_line", name=op.f("ck_chunk_line_range")
        ),
        sa.ForeignKeyConstraint(
            ["source_id"], ["source.id"], name=op.f("fk_chunk_source_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chunk")),
        sa.UniqueConstraint(
            "source_id",
            "chunk_strategy",
            "chunk_key",
            name=op.f("uq_chunk_source_id_chunk_strategy_chunk_key"),
        ),
    )
    op.create_index(
        "ix_chunk_embedding",
        "chunk",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index("ix_chunk_tsv", "chunk", ["tsv"], unique=False, postgresql_using="gin")
    op.create_table(
        "eval_query",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("eval_set_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("relevant_chunk_keys", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.CheckConstraint(
            "cardinality(relevant_chunk_keys) > 0 "
            "AND array_to_string(relevant_chunk_keys, chr(10), '') !~ '(^|\\n)\\s*(\\n|$)'",
            name=op.f("ck_eval_query_has_relevant_keys"),
        ),
        sa.ForeignKeyConstraint(
            ["eval_set_id"],
            ["eval_set.id"],
            name=op.f("fk_eval_query_eval_set_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_eval_query")),
        sa.UniqueConstraint("id", "eval_set_id", name=op.f("uq_eval_query_id_eval_set_id")),
        sa.UniqueConstraint(
            "eval_set_id", "position", name=op.f("uq_eval_query_eval_set_id_position")
        ),
    )
    op.create_table(
        "experiment",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("eval_set_id", sa.Uuid(), nullable=False),
        sa.Column("config", postgresql.JSONB(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "queued",
                "running",
                "done",
                "failed",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="queued",
            nullable=False,
        ),
        sa.Column("progress_done", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("progress_total", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "progress_done >= 0 AND progress_total >= 0 AND progress_done <= progress_total",
            name=op.f("ck_experiment_progress"),
        ),
        sa.ForeignKeyConstraint(
            ["eval_set_id"],
            ["eval_set.id"],
            name=op.f("fk_experiment_eval_set_id"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_experiment")),
        sa.UniqueConstraint("id", "eval_set_id", name=op.f("uq_experiment_id_eval_set_id")),
    )
    op.create_table(
        "experiment_query_result",
        sa.Column("experiment_id", sa.Uuid(), nullable=False),
        sa.Column("variant_label", sa.Text(), nullable=False),
        sa.Column("eval_query_id", sa.Uuid(), nullable=False),
        sa.Column("eval_set_id", sa.Uuid(), nullable=False),
        sa.Column("recall_at_5", sa.Float(), nullable=False),
        sa.Column("recall_at_10", sa.Float(), nullable=False),
        sa.Column("mrr_at_10", sa.Float(), nullable=False),
        sa.Column("ndcg_at_10", sa.Float(), nullable=False),
        sa.Column("first_relevant_rank", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=False),
        sa.CheckConstraint(
            "first_relevant_rank >= 1", name=op.f("ck_experiment_query_result_first_relevant_rank")
        ),
        sa.CheckConstraint("latency_ms >= 0", name=op.f("ck_experiment_query_result_latency")),
        sa.ForeignKeyConstraint(
            ["eval_query_id", "eval_set_id"],
            ["eval_query.id", "eval_query.eval_set_id"],
            name=op.f("fk_experiment_query_result_eval_query_id_eval_set_id"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["experiment_id", "eval_set_id"],
            ["experiment.id", "experiment.eval_set_id"],
            name=op.f("fk_experiment_query_result_experiment_id_eval_set_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "experiment_id",
            "variant_label",
            "eval_query_id",
            name=op.f("pk_experiment_query_result"),
        ),
    )
    op.create_table(
        "experiment_result",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("experiment_id", sa.Uuid(), nullable=False),
        sa.Column("variant_label", sa.Text(), nullable=False),
        sa.Column(
            "metric",
            sa.Enum(
                "recall",
                "mrr",
                "ndcg",
                "latency_p50_ms",
                "latency_p95_ms",
                name="metric",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("k", sa.Integer(), nullable=True),
        sa.Column("value", sa.Float(), nullable=False),
        sa.CheckConstraint(
            "CASE WHEN metric IN ('recall', 'mrr', 'ndcg') THEN k IS NOT NULL AND k >= 1 "
            "ELSE k IS NULL END",
            name=op.f("ck_experiment_result_cutoff"),
        ),
        sa.ForeignKeyConstraint(
            ["experiment_id"],
            ["experiment.id"],
            name=op.f("fk_experiment_result_experiment_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_experiment_result")),
        sa.UniqueConstraint(
            "experiment_id",
            "variant_label",
            "metric",
            "k",
            name=op.f("uq_experiment_result_experiment_id_variant_label_metric_k"),
            postgresql_nulls_not_distinct=True,
        ),
    )


def downgrade() -> None:
    # The extension stays: other schemas in the same database may use it.
    op.drop_table("experiment_result")
    op.drop_table("experiment_query_result")
    op.drop_table("experiment")
    op.drop_table("eval_query")
    op.drop_table("chunk")
    op.drop_table("source")
    op.drop_table("eval_set")
