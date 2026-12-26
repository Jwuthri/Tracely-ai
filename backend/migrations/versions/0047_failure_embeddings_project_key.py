"""failure_embeddings: key the cache by (project_id, trace_id), not trace_id alone.

Trace ids are chosen by the client, so two workspaces can send the same one. Keyed by trace
alone, the second workspace reused the first's vector, or `merge` moved the first's row to it.

Safe on existing rows: `trace_id` was the primary key, so every (project_id, trace_id) pair is
already unique. The composite key leads with `project_id`, which also serves the per-project
reads and deletes.

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-17
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0047"
down_revision: str | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE failure_embeddings DROP CONSTRAINT failure_embeddings_pkey")
    op.execute("ALTER TABLE failure_embeddings ADD PRIMARY KEY (project_id, trace_id)")


def downgrade() -> None:
    # A trace id shared by two workspaces cannot fit the old key. The table is a cache —
    # `rebuild_clusters` re-embeds what is missing — so those rows are dropped, not merged.
    op.execute(
        "DELETE FROM failure_embeddings WHERE trace_id IN ("
        "  SELECT trace_id FROM failure_embeddings GROUP BY trace_id HAVING count(*) > 1)"
    )
    op.execute("ALTER TABLE failure_embeddings DROP CONSTRAINT failure_embeddings_pkey")
    op.execute("ALTER TABLE failure_embeddings ADD PRIMARY KEY (trace_id)")
