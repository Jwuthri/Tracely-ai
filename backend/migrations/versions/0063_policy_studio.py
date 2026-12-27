"""Keep the reviewed clauses and test matrix of each policy audit."""
import sqlalchemy as sa
from alembic import op

revision: str = "0063"
down_revision: str = "0062"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audits", sa.Column("policy", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("audits", "policy")
