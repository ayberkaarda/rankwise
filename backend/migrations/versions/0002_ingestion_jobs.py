"""source identity, ingestion jobs and uploaded documents

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("source", sa.Column("identity", sa.Text(), nullable=True))
    op.execute("UPDATE source SET identity = uri")
    op.alter_column("source", "identity", nullable=False)
    op.create_unique_constraint(op.f("uq_source_kind_identity"), "source", ["kind", "identity"])

    op.add_column("source", sa.Column("fingerprint", sa.Text(), nullable=True))
    op.add_column(
        "source",
        sa.Column(
            "queued_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column(
        "source",
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.create_check_constraint(op.f("ck_source_attempts"), "source", "attempts >= 0")
    op.add_column("source", sa.Column("claim_token", sa.Uuid(), nullable=True))
    op.add_column(
        "source",
        sa.Column("resubmitted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "source", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True)
    )

    op.create_table(
        "source_document",
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["source.id"],
            name=op.f("fk_source_document_source_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("source_id", name=op.f("pk_source_document")),
    )


def downgrade() -> None:
    op.drop_table("source_document")
    op.drop_constraint(op.f("uq_source_kind_identity"), "source", type_="unique")
    op.drop_constraint(op.f("ck_source_attempts"), "source", type_="check")
    for column in (
        "lease_expires_at",
        "resubmitted",
        "claim_token",
        "attempts",
        "queued_at",
        "fingerprint",
        "identity",
    ):
        op.drop_column("source", column)
