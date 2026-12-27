"""Keep previous evaluator definitions when a workspace changes a column."""

import sqlalchemy as sa
from alembic import op

revision: str = "0055"
down_revision: str = "0054"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("evaluators", sa.Column("revision", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("evaluators", sa.Column("revised_at", sa.DateTime(timezone=True)))
    op.add_column("evaluators", sa.Column("restored_from", sa.Integer()))
    op.create_table(
        "evaluator_revisions",
        sa.Column("evaluator_id", sa.String(36), sa.ForeignKey("evaluators.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("revision", sa.Integer(), primary_key=True),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("saved_at", sa.DateTime(timezone=True)),
        sa.Column("restored_from", sa.Integer()),
    )


def downgrade() -> None:
    op.drop_table("evaluator_revisions")
    op.drop_column("evaluators", "restored_from")
    op.drop_column("evaluators", "revised_at")
    op.drop_column("evaluators", "revision")
