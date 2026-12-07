"""traces: prompt-cache token totals on the Postgres per-trace rollup.

`cache_read_tokens` / `cache_write_tokens` sum each span's canonical
`tracely.usage.cache_*_tokens` metadata (written at ingest by `otel/usage._cache_usage`), so the
conversation and turn rows show cached tokens without loading spans. Twin of the ClickHouse
read-time `sum(metadata[...])`. Rows written before this stay 0 until their trace is re-ingested.

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-07
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0043"
down_revision: str | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE traces ADD COLUMN IF NOT EXISTS cache_read_tokens bigint NOT NULL DEFAULT 0, "
        "ADD COLUMN IF NOT EXISTS cache_write_tokens bigint NOT NULL DEFAULT 0"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE traces DROP COLUMN IF EXISTS cache_read_tokens, "
        "DROP COLUMN IF EXISTS cache_write_tokens"
    )
