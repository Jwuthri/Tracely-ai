"""Task environments an operator registered for audits (`services/audit_tasks.py`)."""

from alembic import op

revision: str = "0077"
down_revision: str = "0076"
branch_labels = depends_on = None


def upgrade():
    op.execute(
        "CREATE TABLE IF NOT EXISTS audit_tasks ("
        "name VARCHAR(64) PRIMARY KEY, digest VARCHAR(64) NOT NULL, machine JSON NOT NULL, "
        "instruction TEXT NOT NULL, tests BYTEA NOT NULL, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now())"
    )


def downgrade():
    op.execute("DROP TABLE IF EXISTS audit_tasks")
