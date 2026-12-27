"""Store opt-in per-agent readiness limits."""
import sqlalchemy as sa
from alembic import op

revision: str = "0060"
down_revision: str = "0059"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agents", sa.Column("release_policy", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("agents", "release_policy")
