"""Personal ChatGPT registrations for the self-hosted Assistant."""

import sqlalchemy as sa
from alembic import op

revision: str = "0084"
down_revision: str = "0083"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "chatgpt_connections",
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            sa.String(36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("host_id", sa.String(48), nullable=False),
        sa.Column("credentials", sa.Text(), nullable=False),
        sa.Column("pending", sa.Text(), nullable=False),
        if_not_exists=True,
    )


def downgrade():
    op.drop_table("chatgpt_connections")
