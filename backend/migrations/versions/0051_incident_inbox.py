"""Workspace incident inbox, including resolved episodes and their triage history."""

from alembic import op
import sqlalchemy as sa

revision: str = "0051"
down_revision: str = "0050"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "incidents",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("monitor_id", sa.String(36), sa.ForeignKey("monitors.id", ondelete="SET NULL")),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("trigger", sa.String(40), nullable=False),
        sa.Column("agent", sa.String(256), nullable=False),
        sa.Column("summary", sa.String(500), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("observations", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("assignee", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True)),
        sa.Column("snoozed_until", sa.DateTime(timezone=True)),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("timeline", sa.JSON(), nullable=False),
    )
    op.create_index("ix_incidents_project_resolution", "incidents",
                    ["project_id", "resolved_at", "opened_at"])
    op.create_index("uq_incidents_active", "incidents", ["monitor_id", "agent"],
                    unique=True, postgresql_where=sa.text("resolved_at IS NULL"),
                    sqlite_where=sa.text("resolved_at IS NULL"))


def downgrade() -> None:
    op.drop_table("incidents")
