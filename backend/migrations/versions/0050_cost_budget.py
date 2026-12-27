"""An optional workspace budget in USD cents. No enforcement or billing changes."""

import sqlalchemy as sa
from alembic import op

revision: str = "0050"
down_revision: str = "0049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("monthly_budget_cents", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("projects", "monthly_budget_cents")
