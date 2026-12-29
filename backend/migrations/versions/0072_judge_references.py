"""Project-scoped reference sets for judge monitoring."""

import sqlalchemy as sa
from alembic import op

revision: str = "0072"
down_revision: str = "0071"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "judge_references",
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.UniqueConstraint("project_id", "digest", name="uq_judge_reference"),
    )


def downgrade():
    op.drop_table("judge_references")
