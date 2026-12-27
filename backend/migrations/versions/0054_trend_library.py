"""Bounded workspace collection of saved investigations and deployment notes."""

import sqlalchemy as sa
from alembic import op

revision: str = "0054"
down_revision: str = "0053"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("trend_library", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("projects", "trend_library")
