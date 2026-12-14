"""let a role that does not own the chunks refresh their statistics

PostgreSQL 16 reserves ANALYZE for the owner of a table. The worker needs it before an experiment,
and should not own anything.

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The fixed search path keeps the caller from slipping other objects into the function, which
    # runs with the rights of the owner.
    op.execute(
        """
        CREATE FUNCTION analyze_chunk() RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$ BEGIN ANALYZE public.chunk; END $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION analyze_chunk() FROM PUBLIC")


def downgrade() -> None:
    op.execute("DROP FUNCTION analyze_chunk()")
