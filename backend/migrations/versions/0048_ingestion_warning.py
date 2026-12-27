"""Optional project inactivity warning and latest-span lookup for Postgres."""

from alembic import op
import sqlalchemy as sa

revision: str = "0048"
down_revision: str = "0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Keep ingest writable while building the index on existing span stores.
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS events_agent_received "
            "ON events (project_id, agent_id, created_at DESC) WHERE internal_kind = ''"
        )
    op.add_column("projects", sa.Column("ingestion_warning_minutes", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("projects", "ingestion_warning_minutes")
    op.drop_index("events_agent_received", table_name="events")
