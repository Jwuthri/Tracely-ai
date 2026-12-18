"""audit scans: one question asked over every rollout of a finished audit run.

- `audit_scans`        — the question, its answer type, the judge model, budget and spend.
- `audit_scan_results` — one answer per (scan, rollout): value, explanation, verified
                         highlights, whether the model refused or the call failed, and
                         which attempt of the rollout it read (a retry replaces attempts).

Both are derived data, like the runs they read: `project_data_delete` and `audit_delete` remove
them before the runs and rollouts they point at (plain FKs, no cascade).

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0046"
down_revision: str | None = "0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "audit_scans",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id"), index=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("audit_runs.id"), index=True),
        sa.Column("question", sa.Text(), server_default=""),
        sa.Column("answer_spec", sa.JSON(), nullable=True),
        sa.Column("model", sa.String(200), server_default=""),
        sa.Column("status", sa.String(16), server_default="RUNNING"),
        sa.Column("error", sa.Text(), server_default=""),
        sa.Column("budget_usd", sa.Float(), server_default="0"),
        sa.Column("spend_usd", sa.Float(), server_default="0"),
        sa.Column("created_by", sa.String(128), server_default="ui"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "audit_scan_results",
        sa.Column("scan_id", sa.String(36), sa.ForeignKey("audit_scans.id"), primary_key=True),
        # Indexed on its own: the primary key leads with scan_id, and deleting rollouts checks this
        # FK once per deleted row.
        sa.Column("rollout_id", sa.String(36), sa.ForeignKey("audit_rollouts.id"), primary_key=True, index=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id"), index=True),
        sa.Column("value", sa.JSON(), nullable=True),
        sa.Column("explanation", sa.Text(), server_default=""),
        sa.Column("highlights", sa.JSON(), server_default="[]"),
        sa.Column("refusal", sa.Boolean(), server_default=sa.false()),
        sa.Column("error", sa.Text(), server_default=""),
        sa.Column("attempt", sa.Integer(), server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("audit_scan_results")
    op.drop_table("audit_scans")
