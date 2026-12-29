"""Shared Home inbox triage metadata."""

import sqlalchemy as sa
from alembic import op

revision: str = "0074"
down_revision: str = "0073"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "inbox_state",
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("item", sa.String(64), primary_key=True),
        sa.Column("revision", sa.String(36), nullable=False),
        sa.Column("owner", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("snoozed_until", sa.DateTime(timezone=True)),
        sa.Column("resolved", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("inbox_state")
