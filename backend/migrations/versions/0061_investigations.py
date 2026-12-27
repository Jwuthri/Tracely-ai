"""Per-audit triage keyed by agent and flagged behaviours."""
import sqlalchemy as sa
from alembic import op

revision: str = "0061_inv"
down_revision: str = "0060"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audits", sa.Column("investigations", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("audits", "investigations")
