"""Persist open agent incidents and their comparison baselines."""

from alembic import op
import sqlalchemy as sa

revision: str = "0049"
down_revision: str = "0048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("monitors", sa.Column("incident", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("monitors", "incident")
