"""evaluation sets bound to a source, experiment jobs and what they measured

Nothing wrote to the evaluation tables before this revision, so they are expected to be empty. The
new NOT NULL columns have no default on purpose: rows that exist all the same make it fail.

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("eval_set", sa.Column("source_id", sa.Uuid(), nullable=False))
    op.create_foreign_key(
        op.f("fk_eval_set_source_id"),
        "eval_set",
        "source",
        ["source_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.add_column("eval_set", sa.Column("sha256", sa.Text(), nullable=False))
    op.add_column(
        "eval_set",
        sa.Column("superseded", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.drop_constraint(op.f("uq_eval_set_name"), "eval_set", type_="unique")
    op.create_index(
        "uq_eval_set_current_name",
        "eval_set",
        ["name"],
        unique=True,
        postgresql_where=sa.text("NOT superseded"),
    )

    op.add_column("eval_query", sa.Column("key", sa.Text(), nullable=False))
    op.create_unique_constraint(
        op.f("uq_eval_query_eval_set_id_key"), "eval_query", ["eval_set_id", "key"]
    )

    op.add_column("experiment", sa.Column("source_fingerprint", sa.Text(), nullable=True))
    op.add_column("experiment", sa.Column("provenance", postgresql.JSONB(), nullable=True))
    op.add_column(
        "experiment",
        sa.Column(
            "queued_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column(
        "experiment",
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.create_check_constraint(op.f("ck_experiment_attempts"), "experiment", "attempts >= 0")
    op.add_column("experiment", sa.Column("claim_token", sa.Uuid(), nullable=True))
    op.add_column(
        "experiment", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True)
    )

    op.create_table(
        "experiment_comparison",
        sa.Column("experiment_id", sa.Uuid(), nullable=False),
        sa.Column("variant_label", sa.Text(), nullable=False),
        sa.Column("baseline_label", sa.Text(), nullable=False),
        sa.Column("delta", sa.Float(), nullable=False),
        sa.Column("ci_low", sa.Float(), nullable=True),
        sa.Column("ci_high", sa.Float(), nullable=True),
        sa.CheckConstraint(
            "num_nulls(ci_low, ci_high) = 2 "
            "OR num_nulls(ci_low, ci_high) = 0 AND ci_low <= ci_high",
            name=op.f("ck_experiment_comparison_interval"),
        ),
        sa.CheckConstraint(
            "variant_label <> baseline_label", name=op.f("ck_experiment_comparison_baseline")
        ),
        sa.ForeignKeyConstraint(
            ["experiment_id"],
            ["experiment.id"],
            name=op.f("fk_experiment_comparison_experiment_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "experiment_id", "variant_label", name=op.f("pk_experiment_comparison")
        ),
    )

    op.drop_constraint(
        op.f("ck_experiment_query_result_latency"), "experiment_query_result", type_="check"
    )
    op.alter_column(
        "experiment_query_result",
        "latency_ms",
        new_column_name="latencies_ms",
        type_=postgresql.ARRAY(sa.Float()),
        postgresql_using="ARRAY[latency_ms]",
    )
    op.create_check_constraint(
        op.f("ck_experiment_query_result_latencies"),
        "experiment_query_result",
        "cardinality(latencies_ms) > 0 AND array_position(latencies_ms, NULL) IS NULL "
        "AND 0 <= ALL (latencies_ms)",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_experiment_query_result_latencies"), "experiment_query_result", type_="check"
    )
    op.alter_column(
        "experiment_query_result",
        "latencies_ms",
        new_column_name="latency_ms",
        type_=sa.Float(),
        postgresql_using="latencies_ms[1]",
    )
    op.create_check_constraint(
        op.f("ck_experiment_query_result_latency"), "experiment_query_result", "latency_ms >= 0"
    )
    op.drop_table("experiment_comparison")

    op.drop_constraint(op.f("ck_experiment_attempts"), "experiment", type_="check")
    for column in (
        "lease_expires_at",
        "claim_token",
        "attempts",
        "queued_at",
        "provenance",
        "source_fingerprint",
    ):
        op.drop_column("experiment", column)

    op.drop_constraint(op.f("uq_eval_query_eval_set_id_key"), "eval_query", type_="unique")
    op.drop_column("eval_query", "key")

    op.drop_index("uq_eval_set_current_name", "eval_set")
    # Fails if a set has several versions, because the old schema cannot hold them.
    op.create_unique_constraint(op.f("uq_eval_set_name"), "eval_set", ["name"])
    op.drop_column("eval_set", "superseded")
    op.drop_column("eval_set", "sha256")
    op.drop_constraint(op.f("fk_eval_set_source_id"), "eval_set", type_="foreignkey")
    op.drop_column("eval_set", "source_id")
