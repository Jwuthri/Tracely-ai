"""The Trends page says "last 14 days": every number on it must be read over those 14 days.

The failure rate and the gate pass-rate were all-time totals, and the per-day gate bars covered
every gate ever run (MM-DD labels from different years then collided). The span-store halves are
checked against fakes here (and on real Postgres in test_span_store_pg); the registry half on
SQLite.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from tracely.infrastructure.clickhouse import async_reader as ch_reads
from tracely.infrastructure.db import models
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.base import Base
from tracely.infrastructure.spans import reads as pg_reads


class _FakeCH:
    def __init__(self):
        self.sql, self.params = "", {}

    async def query(self, sql, parameters=None):
        self.sql, self.params = " ".join(sql.split()), parameters or {}

        class R:
            result_rows = [(10, 3)]

        return R()


async def test_clickhouse_totals_are_windowed_like_the_daily_chart(monkeypatch):
    fake = _FakeCH()

    async def _get():
        return fake

    monkeypatch.setattr(ch_reads, "get_async_client", _get)
    assert await ch_reads.trace_failure_totals("p1", 14, ["adv"]) == (10, 3)
    assert fake.params["d"] == 14
    assert "start_time >= subtractDays(now(), {d:UInt32})" in fake.sql
    # failures are counted among the window's traces, so failures <= traces
    assert "uniqExactIf(trace_id, trace_id IN (" in fake.sql and "FROM events FINAL" in fake.sql


async def test_postgres_totals_are_windowed_like_the_daily_chart(monkeypatch):
    seen: dict = {}

    async def fake_rows(sql, params=None):
        seen["sql"], seen["params"] = " ".join(sql.split()), params
        return [(10, 3)]

    monkeypatch.setattr(pg_reads, "aquery_rows", fake_rows)
    assert await pg_reads.trace_failure_totals("p1", 14, ["adv"]) == (10, 3)
    assert seen["params"]["d"] == 14
    assert "ts_min >= now() - make_interval(days => :d)" in seen["sql"]


@pytest.fixture
def db():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(
        eng,
        tables=[
            models.Agent.__table__, models.GateRun.__table__, models.FailureCluster.__table__,
            models.EvaluationCase.__table__,
        ],
    )
    with Session(eng) as s:
        yield s
    eng.dispose()


def test_gate_stats_cover_only_the_window(db):
    now = datetime.now(UTC)
    for gid, status, age in (
        ("recent-pass", "PASS", 1), ("recent-fail", "FAIL", 2), ("last-year", "PASS", 365),
        ("old-pass", "PASS", 30),
    ):
        db.add(models.GateRun(
            id=gid, project_id="p1", agent_id="a1", env="ci", status=status,
            created_at=now - timedelta(days=age),
        ))
    db.commit()
    out = repo.gate_cluster_trends(db, "p1", 14)
    assert out["gate_runs"] == 2
    assert out["gate_pass_rate"] == 0.5
    assert len(out["gates_daily"]) == 2  # the gate from a year ago no longer shares an MM-DD bar
