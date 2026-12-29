"""Opt-in hourly Petri investigations and bounded evidence history."""

import sqlalchemy as sa
from alembic import op

revision: str = "0073"
down_revision: str = "0072"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "petri_autopilot",
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("revision", sa.String(36), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("due", sa.Integer(), nullable=False),
        sa.Column("budget", sa.Integer(), nullable=False),
        sa.Column("history", sa.JSON(), nullable=False),
    )


def downgrade():
    op.drop_table("petri_autopilot")
