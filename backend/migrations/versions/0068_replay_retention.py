"""Opt-in expiry for workspace replay media."""

import sqlalchemy as sa
from alembic import op

revision: str = "0068"
down_revision: str = "0067"
branch_labels = depends_on = None


def upgrade():
    op.add_column("projects", sa.Column("replay_retention_days", sa.Integer(), nullable=True))


def downgrade():
    op.drop_column("projects", "replay_retention_days")
