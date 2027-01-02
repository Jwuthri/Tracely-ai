"""Connected GitHub repositories and the fixes proposed for issues."""

import sqlalchemy as sa
from alembic import op

revision: str = "0081"
down_revision: str = "0074"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "github_repositories",
        sa.Column("agent_id", sa.String(36), sa.ForeignKey("agents.id"), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("host", sa.String(300), nullable=False),
        sa.Column("repo", sa.String(200), nullable=False),
        sa.Column("path", sa.String(500), nullable=False),
        sa.Column("token_encrypted", sa.String(2000), nullable=False),
        sa.Column("token_expires", sa.String(40), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "fix_proposals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "cluster_id",
            sa.String(36),
            sa.ForeignKey("failure_clusters.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("error", sa.String(1000), nullable=False),
        sa.Column("host", sa.String(300), nullable=False),
        sa.Column("repo", sa.String(200), nullable=False),
        sa.Column("base_sha", sa.String(64), nullable=False),
        sa.Column("diagnosis", sa.Text(), nullable=False),
        sa.Column("diff", sa.Text(), nullable=False),
        sa.Column("files", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("requested_by", sa.String(36)),
        sa.Column("opened_by", sa.String(36)),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("pr_number", sa.Integer()),
        sa.Column("pr_state", sa.String(16), nullable=False),
        sa.Column("head_sha", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("fix_proposals")
    op.drop_table("github_repositories")
