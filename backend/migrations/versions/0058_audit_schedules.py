"""Opt-in continuous audit schedules. Existing audits stay manual."""

import sqlalchemy as sa
from alembic import op

revision: str = "0058"
down_revision: str = "0057"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "audit_schedules",
        sa.Column(
            "audit_id",
            sa.String(36),
            sa.ForeignKey("audits.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("policy", sa.JSON(), nullable=False),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.Column("check_at", sa.Float(), nullable=False),
    )
    op.create_index("ix_audit_schedules_check_at", "audit_schedules", ["check_at"])


def downgrade() -> None:
    op.drop_table("audit_schedules")
