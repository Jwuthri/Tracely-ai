"""Workspace fallback model prices and monthly budget notification checkpoints."""

import sqlalchemy as sa
from alembic import op

revision: str = "0052"
down_revision: str = "0051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("model_rates", sa.JSON(), nullable=True))
    op.add_column("projects", sa.Column("budget_notifications", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("projects", "budget_notifications")
    op.drop_column("projects", "model_rates")
