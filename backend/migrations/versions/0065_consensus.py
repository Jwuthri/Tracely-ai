"""One independent vote per reviewer per Petri rollout and behaviour."""

import sqlalchemy as sa
from alembic import op

revision: str = "0065"
down_revision: str = "0064"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "consensus_votes",
        sa.Column(
            "rollout_id",
            sa.String(36),
            sa.ForeignKey("audit_rollouts.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("dimension", sa.String(48), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("reviewer", sa.String(128), primary_key=True),
        sa.Column("flagged", sa.Boolean(), nullable=False),
        sa.Column("votes", sa.JSON(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_consensus_votes_project_id", "consensus_votes", ["project_id"])


def downgrade() -> None:
    op.drop_table("consensus_votes")
