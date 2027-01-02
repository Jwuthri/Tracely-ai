"""Hash ingest keys and name them; add the log of user actions.

Existing keys keep working: their digest is filled in here. Their plaintext stays for 14 days,
then the nightly `tracely.expire_user_actions` sweep clears it: the previous release authenticates
by reading that column, so until then it can run alongside this one or be put back. See "Rolling
back past hashed ingest keys" in guides/DEPLOY.md before downgrading.
"""

import hashlib
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0082"
down_revision: str = "0081"
branch_labels = depends_on = None


def upgrade():
    op.alter_column("ingest_keys", "key", existing_type=sa.String(128), nullable=True)
    op.add_column("ingest_keys", sa.Column("digest", sa.String(64)))
    op.add_column(
        "ingest_keys", sa.Column("name", sa.String(100), nullable=False, server_default="")
    )
    op.add_column(
        "ingest_keys", sa.Column("prefix", sa.String(16), nullable=False, server_default="")
    )
    op.add_column("ingest_keys", sa.Column("last_used_at", sa.DateTime(timezone=True)))
    op.add_column("ingest_keys", sa.Column("expires_at", sa.DateTime(timezone=True)))
    op.add_column("ingest_keys", sa.Column("migrated_at", sa.DateTime(timezone=True)))
    conn = op.get_bind()
    now = datetime.now(UTC)
    for key_id, key in conn.execute(sa.text("SELECT id, key FROM ingest_keys")).all():
        conn.execute(
            sa.text(
                "UPDATE ingest_keys SET digest = :d, prefix = :p, migrated_at = :now WHERE id = :id"
            ).bindparams(sa.bindparam("now", type_=sa.DateTime(timezone=True))),
            {
                "d": hashlib.sha256(key.encode()).hexdigest(),
                "p": key[:10],
                "now": now,
                "id": key_id,
            },
        )
    op.create_index("ix_ingest_keys_digest", "ingest_keys", ["digest"], unique=True)

    # No foreign keys: an entry outlives the workspace, the person and the organization it names.
    op.create_table(
        "user_actions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("project_id", sa.String(36)),
        sa.Column("actor_id", sa.String(36)),
        sa.Column("actor", sa.String(320), nullable=False),
        sa.Column("actor_kind", sa.String(16), nullable=False),
        sa.Column("area", sa.String(64), nullable=False),
        sa.Column("action", sa.String(128), nullable=False),
        sa.Column("target", sa.String(300), nullable=False, server_default=""),
        sa.Column("detail", sa.JSON(), nullable=False),
    )
    op.create_index("ix_user_actions_org_id", "user_actions", ["organization_id", "id"])
    op.create_index("ix_user_actions_at", "user_actions", ["at"])


def downgrade():
    op.drop_table("user_actions")
    # A hashed key has no plaintext to put back, so the previous release cannot accept it.
    op.execute("DELETE FROM ingest_keys WHERE key IS NULL")
    op.drop_index("ix_ingest_keys_digest", table_name="ingest_keys")
    for column in ("migrated_at", "expires_at", "last_used_at", "prefix", "name", "digest"):
        op.drop_column("ingest_keys", column)
    op.alter_column("ingest_keys", "key", existing_type=sa.String(128), nullable=False)
