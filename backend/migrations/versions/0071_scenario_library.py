"""Workspace scenario library."""

import sqlalchemy as sa
from alembic import op

revision: str = "0071"
down_revision: str = "0070"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "scenario_library_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("series", sa.String(36), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(100), nullable=False),
        sa.Column("flow", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("project_id", "series", "revision", name="uq_library_revision"),
    )
    op.create_index("ix_library_recent", "scenario_library_versions", ["project_id", "created_at"])


def downgrade():
    op.drop_table("scenario_library_versions")
