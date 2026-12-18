"""The Alembic chain and the audit-scan migration, without a Postgres: the suite builds its schema
with `create_all`, so nothing else reads the migration files before a deploy runs them.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

_MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def test_the_chain_has_one_head():
    """Two branches that each add a revision on the same parent merge with no git conflict (the
    file names differ), and every deploy's `alembic upgrade head` then refuses to run."""
    config = Config()
    config.set_main_option("script_location", str(_MIGRATIONS))
    assert len(ScriptDirectory.from_config(config).get_heads()) == 1


def test_the_audit_scan_results_table_indexes_its_rollout_fk_and_records_the_attempt():
    """The primary key leads with scan_id, so without its own index every rollout deleted checks
    the FK by scanning the whole table, every workspace's rows included."""
    spec = importlib.util.spec_from_file_location("m0046", _MIGRATIONS / "versions" / "0046_audit_scans.py")
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
        found = inspect(conn)
        indexes = [ix["column_names"] for ix in found.get_indexes("audit_scan_results")]
        columns = {c["name"] for c in found.get_columns("audit_scan_results")}
    assert ["rollout_id"] in indexes
    assert "attempt" in columns
