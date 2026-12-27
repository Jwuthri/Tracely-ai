"""Keep confirmed historical cost estimates and their applied rates."""

import sqlalchemy as sa
from alembic import op

revision: str = "0056"
down_revision: str = "0055"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cost_recoveries",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("details", sa.JSON(), nullable=False),
    )
    op.create_index("ix_cost_recovery_project", "cost_recoveries", ["project_id", "created_at"])


def downgrade() -> None:
    op.drop_table("cost_recoveries")
