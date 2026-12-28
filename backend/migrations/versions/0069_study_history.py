"""Bounded, opt-in Petri studies and project-scoped history."""

import sqlalchemy as sa
from alembic import op

revision: str = "0069"
down_revision: str = "0068"
branch_labels = depends_on = None


def upgrade():
    def common():
        return (
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column(
                "project_id",
                sa.String(36),
                sa.ForeignKey("projects.id", ondelete="CASCADE"),
                nullable=False,
                index=True,
            ),
        )

    op.create_table(
        "study_schedules",
        *common(),
        sa.Column("measurement", sa.String(36), nullable=False),
        sa.Column("due", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("remaining", sa.Integer(), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
    )
    op.create_table(
        "study_results",
        *common(),
        sa.Column("measurement", sa.String(36), nullable=False, index=True),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("agent", sa.String(128), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
    )


def downgrade():
    op.drop_table("study_results")
    op.drop_table("study_schedules")
