"""Point a simulated gate at a pull request's preview deployment, and record which commit it ran.

`agent_endpoints.approved_hosts` lists the hosts a signed-in user lets CI target. On `gate_runs`:
the URL this run used instead of the saved endpoint, and the result of the commit check.
"""

from alembic import op

revision: str = "0076"
down_revision: str = "0074"
branch_labels = depends_on = None


def upgrade():
    op.execute(
        "ALTER TABLE agent_endpoints ADD COLUMN IF NOT EXISTS approved_hosts JSON NOT NULL DEFAULT '[]'"
    )
    op.execute(
        "ALTER TABLE gate_runs "
        "ADD COLUMN IF NOT EXISTS endpoint_url VARCHAR(1000) NOT NULL DEFAULT '', "
        "ADD COLUMN IF NOT EXISTS revision_check VARCHAR(16) NOT NULL DEFAULT '', "
        "ADD COLUMN IF NOT EXISTS served_revision VARCHAR(64) NOT NULL DEFAULT ''"
    )


def downgrade():
    op.execute(
        "ALTER TABLE gate_runs DROP COLUMN IF EXISTS endpoint_url, "
        "DROP COLUMN IF EXISTS revision_check, DROP COLUMN IF EXISTS served_revision"
    )
    op.execute("ALTER TABLE agent_endpoints DROP COLUMN IF EXISTS approved_hosts")
