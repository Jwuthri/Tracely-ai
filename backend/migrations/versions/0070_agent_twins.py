"""Per-agent simulation profiles and release alternatives."""

import sqlalchemy as sa
from alembic import op

revision: str = "0070"
down_revision: str = "0069"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "agent_twins",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            index=True,
            nullable=False,
        ),
        sa.Column(
            "agent_id",
            sa.String(36),
            sa.ForeignKey("agents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.UniqueConstraint("project_id", "agent_id", name="uq_twin_agent"),
    )


def downgrade():
    op.drop_table("agent_twins")
