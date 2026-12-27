"""Explicit Petri campaign approvals and round reservations."""

import sqlalchemy as sa
from alembic import op

revision: str = "0064"
down_revision: str = "0063"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "audit_campaigns",
        sa.Column(
            "source_id",
            sa.String(36),
            sa.ForeignKey("audit_runs.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.Column("check_at", sa.Float(), nullable=False),
    )
    op.create_index("ix_audit_campaigns_check_at", "audit_campaigns", ["check_at"])


def downgrade() -> None:
    op.drop_table("audit_campaigns")
