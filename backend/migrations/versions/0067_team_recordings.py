"""Opt-in recordings of Petri team decisions."""

import sqlalchemy as sa
from alembic import op

revision: str = "0067"
down_revision: str = "0066"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "team_recordings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("data", sa.JSON(), nullable=False),
    )


def downgrade():
    op.drop_table("team_recordings")
