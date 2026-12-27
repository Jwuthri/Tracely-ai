"""Keep issue decisions and the evidence used for each assignment."""

import sqlalchemy as sa
from alembic import op

revision: str = "0053"
down_revision: str = "0052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("failure_clusters", sa.Column("triage", sa.JSON(), nullable=True))
    op.add_column("cluster_members", sa.Column("evidence", sa.JSON(), nullable=True))
    op.create_index("ix_cluster_members_trace_id", "cluster_members", ["trace_id"])


def downgrade() -> None:
    op.drop_index("ix_cluster_members_trace_id", table_name="cluster_members")
    op.drop_column("cluster_members", "evidence")
    op.drop_column("failure_clusters", "triage")
