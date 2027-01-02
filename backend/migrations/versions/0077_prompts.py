"""Prompt versions, their movable labels, and playground grids."""

import sqlalchemy as sa
from alembic import op

revision: str = "0077"
down_revision: str = "0076"
branch_labels = depends_on = None


def project(**kw):
    return sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), **kw)


def created():
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade():
    op.create_table(
        "prompt_versions",
        project(primary_key=True),
        sa.Column("name", sa.String(100), primary_key=True),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("content", sa.JSON, nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("note", sa.String(500), nullable=False),
        sa.Column("author", sa.String(320), nullable=False),
        created(),
    )
    op.create_table(
        "prompt_labels",
        project(primary_key=True),
        sa.Column("name", sa.String(100), primary_key=True),
        sa.Column("label", sa.String(40), primary_key=True),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("moved_by", sa.String(320), nullable=False),
        sa.Column("moved_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id", "name", "version"],
            ["prompt_versions.project_id", "prompt_versions.name", "prompt_versions.version"],
            ondelete="CASCADE",
        ),
    )
    op.create_table(
        "playground_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        project(nullable=False, index=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("error", sa.String(500), nullable=False),
        sa.Column("config", sa.JSON, nullable=False),
        sa.Column("total", sa.Integer, nullable=False),
        *(sa.Column(k, sa.Float, nullable=False) for k in ("budget_usd", "spend_usd", "lease_until", "touched_at")),
        sa.Column("lease", sa.String(36), nullable=False),
        sa.Column("experiments", sa.JSON, nullable=False),
        created(),
    )
    op.create_table(
        "playground_cells",
        sa.Column(
            "run_id", sa.String(36), sa.ForeignKey("playground_runs.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("position", sa.Integer, primary_key=True),
        sa.Column("result", sa.JSON, nullable=False),
    )


def downgrade():
    for table in ("playground_cells", "playground_runs", "prompt_labels", "prompt_versions"):
        op.drop_table(table)
