"""One time-window rule in both span stores (design doc 14 §5): a trace belongs to the window its
FIRST span started in, and everything it shows is the whole trace.

Before, ClickHouse kept a trace when any span started in the window and totalled only those spans
(a trace straddling the start showed partial turns, tokens and cost; one crossing midnight counted
on two days), while Postgres kept a trace that merely overlapped the window (`ts_max >= from`).
The SQL is checked against fakes here — no ClickHouse or Postgres on this machine — and on real
Postgres in test_span_store_pg."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tracely.infrastructure.clickhouse import async_reader as ch
from tracely.infrastructure.spans import reads as pg


class _CH:
    def __init__(self):
        self.sql: list[str] = []

    async def query(self, sql, parameters=None):
        self.sql.append(" ".join(sql.split()))

        class R:
            column_names: list = []
            result_rows: list = []

        return R()


@pytest.fixture
def ch_sql(monkeypatch):
    fake = _CH()

    async def _get():
        return fake

    monkeypatch.setattr(ch, "get_async_client", _get)
    return fake.sql


@pytest.fixture
def pg_sql(monkeypatch):
    seen: list[str] = []

    async def rows(sql, params=None):
        seen.append(" ".join(sql.split()))
        return []

    monkeypatch.setattr(pg, "aquery_rows", rows)
    return seen


_TRACE_START = "GROUP BY trace_id HAVING min(start_time) >="


async def test_clickhouse_windowed_reads_key_on_the_traces_first_span(ch_sql):
    await ch.traces_in_window("p", 7)
    await ch.trace_failure_samples_in_window("p", 15, [])
    await ch.daily_trace_failures("p", 14)
    await ch.trace_failure_totals("p", 14)
    await ch.ops_metrics("p", 14)
    assert len(ch_sql) == 7
    for sql in ch_sql:
        assert _TRACE_START in sql, sql[:120]
    # a trace is dated once, by its first span, not once per span's day
    assert "toDate(min(start_time)) AS d" in ch_sql[2]


async def test_clickhouse_traces_list_shows_whole_traces(ch_sql):
    await ch.sessions_overview("p", 10, 0, from_ts="2026-01-01", to_ts="2026-01-02", count_only=True)
    sql = ch_sql[0]
    assert "HAVING min(start_time) >= parseDateTimeBestEffort({from:String}) AND " \
           "min(start_time) < parseDateTimeBestEffort({to:String})" in sql
    # the trace's later spans are NOT cut at `to`: its row is the whole trace
    assert "AND start_time < parseDateTimeBestEffort" not in sql
    ch_sql.clear()
    await ch.sessions_overview("p", 10, 0, to_ts="2026-01-02", count_only=True)
    assert "HAVING min(start_time) < parseDateTimeBestEffort({to:String})" in ch_sql[0]


async def test_postgres_windowed_reads_key_on_ts_min(pg_sql):
    await pg.traces_in_window("p", 7)
    await pg.trace_failure_samples_in_window("p", 15, [])
    await pg.sessions_overview("p", 10, 0, from_ts="2026-01-01", to_ts="2026-01-02", count_only=True)
    await pg.ops_metrics("p", 14)
    assert "ts_min >= now()" in pg_sql[0]
    assert "ts_min >= now()" in pg_sql[1]
    assert "tr.ts_min >= CAST(CAST(:from AS text) AS timestamptz)" in pg_sql[2]
    # span-level ops reads take the spans of the traces that STARTED in the window
    for sql in pg_sql[-2:]:
        assert "trace_id IN (SELECT trace_id FROM traces t WHERE t.project_id = :p AND t.ts_min >=" in sql


def test_no_postgres_read_windows_on_the_trace_end():
    src = (Path(pg.__file__)).read_text()
    assert not re.search(r"ts_max\s*>=", src), "a window on ts_max is the old overlap rule"
