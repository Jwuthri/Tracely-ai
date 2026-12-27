"""Pin a confirmed Petri finding to its scripted regression scenario."""

import sqlalchemy as sa
from alembic import op

revision: str = "0057"
down_revision: str = "0056"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("scenarios", sa.Column("audit_rollout_id", sa.String(36)))
    op.add_column("scenarios", sa.Column("audit_evidence", sa.JSON()))
    op.add_column(
        "scenarios",
        sa.Column("audit_dismissed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_scenarios_audit_rollout_id", "scenarios", ["audit_rollout_id"], unique=True)


def downgrade():
    op.drop_index("ix_scenarios_audit_rollout_id", table_name="scenarios")
    for name in ("audit_dismissed", "audit_evidence", "audit_rollout_id"):
        op.drop_column("scenarios", name)
