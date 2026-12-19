"""One time-window rule in both span stores (design doc 14 §5, change 9): a trace belongs to the
window its FIRST span started in, and everything it shows is the whole trace.

Before, ClickHouse kept a trace when any span started in the window and totalled only those spans
(a trace straddling the start showed partial turns, tokens and cost; one crossing midnight counted
on two days), while Postgres kept a trace that merely overlapped the window (`ts_max >= from`).

No ClickHouse or Postgres runs on this machine, so the SQL each read sends is checked against
fakes, one test per read and store. The behaviour on rows — a trace straddling `from`, one
straddling `to`, one inside — is pinned on real Postgres in test_span_store_pg (skipped here)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tracely.infrastructure.clickhouse import async_reader as ch
from tracely.infrastructure.spans import reads as pg

SLACK = f"toIntervalHour({ch.TRACE_WINDOW_SLACK_HOURS})"


class _CH:
    def __init__(self, first_rows: list[dict] | None = None):
        self.sql: list[str] = []
        self._first = first_rows or []

    async def query(self, sql, parameters=None):
        self.sql.append(" ".join(sql.split()))
        rows = self._first if len(self.sql) == 1 else []

        class R:
            column_names = list(rows[0]) if rows else []
            result_rows = [tuple(r.values()) for r in rows]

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


def _assert_started_in(sql: str, lo: str) -> None:
    """The `_started_in` shape: outer prune at `lo`, trace start decided over a bounded look-back,
    and Tracely's own runs still excluded."""
    outer, _, sub = sql.partition("trace_id IN (SELECT trace_id FROM events FINAL")
    assert sub, "no trace-start subquery"
    assert f"AND start_time >= {lo}" in outer
    assert f"start_time >= ({lo}) - {SLACK}" in sql
    assert f"HAVING min(start_time) >= {lo}" in sql
    assert "internal_kind = ''" in sql  # `_REAL` untouched


# ── ClickHouse, one read at a time ───────────────────────────────────────────


async def test_ch_traces_in_window(ch_sql):
    await ch.traces_in_window("p", 7)
    _assert_started_in(ch_sql[0], "now() - toIntervalDay({d:UInt32})")


# Monitors are the exception: a trace counts by its LAST activity in the window (the user's
# choice), so a run longer than the window still reaches the alert once it is graded.
_CH_ACTIVE = "HAVING max(coalesce(end_time, start_time)) >= now() - toIntervalMinute({w:UInt32})"
_CH_SCAN = f"start_time >= now() - toIntervalMinute({ch.MONITOR_SCAN_WINDOWS} * {{w:UInt32}})"


async def test_ch_monitor_failure_samples_count_by_last_activity(ch_sql):
    await ch.trace_failure_samples_in_window("p", 15, ["adv"])
    sql = ch_sql[0]
    assert _CH_SCAN in sql and _CH_ACTIVE in sql
    assert "HAVING min(start_time)" not in sql  # not the trace-start rule
    assert "name NOT IN {adv:Array(String)}" in sql  # verdict policy untouched
    assert "internal_kind = ''" in sql  # `_REAL` untouched


async def test_ch_score_monitor_agent_filter_only_attributes(ch_sql):
    """Graded in the window is the rule; the agent filter must not also ask when the agent was
    active, or a sub-agent that finished before the trace was graded loses its score."""
    await ch.score_samples_in_window("p", "quality", 15, "bot")
    sql = ch_sql[0]
    assert _CH_SCAN in sql
    assert "coalesce(end_time, start_time)" not in sql
    assert "start_time >= now() - toIntervalMinute({w:UInt32})" not in sql
    assert "s.created_at >= now() - toIntervalMinute({w:UInt32})" in sql  # graded in the window


async def test_ch_monitor_reads_only_the_sampled_traces_scores(ch_sql):
    await ch.trace_failure_samples_in_window("p", 15, [])
    assert "AND trace_id IN (SELECT trace_id FROM trace_meta)" in ch_sql[0]


async def test_ch_daily_chart_dates_a_trace_once(ch_sql):
    await ch.daily_trace_failures("p", 14)
    _assert_started_in(ch_sql[0], "subtractDays(now(), {d:UInt32})")
    assert "toDate(min(start_time)) AS d" in ch_sql[0]


async def test_ch_trend_totals(ch_sql):
    await ch.trace_failure_totals("p", 14)
    _assert_started_in(ch_sql[0], "subtractDays(now(), {d:UInt32})")


async def test_ch_ops_metrics_all_three_scans(ch_sql):
    await ch.ops_metrics("p", 14)
    assert len(ch_sql) == 3  # daily, per model, slowest spans
    for sql in ch_sql:
        _assert_started_in(sql, "subtractDays(now(), {d:UInt32})")


async def test_ch_traces_list_shows_whole_traces(ch_sql):
    await ch.sessions_overview("p", 10, 0, from_ts="2026-01-01", to_ts="2026-01-02", count_only=True)
    sql = ch_sql[0]
    _assert_started_in(sql, "parseDateTimeBestEffort({from:String})")
    assert "AND min(start_time) < parseDateTimeBestEffort({to:String})" in sql
    # The trace's own spans run past `to` (only the subquery deciding its START stops there),
    # up to the slack.
    outer = sql.split("trace_id IN (SELECT trace_id FROM events FINAL")[0]
    assert "start_time < parseDateTimeBestEffort({to:String})" not in outer
    assert f"start_time < (parseDateTimeBestEffort({{to:String}})) + {SLACK}" in outer


async def test_ch_traces_list_page_text_reads_the_same_spans(monkeypatch):
    """The page's second query (display text) reads the picked traces' spans with the same
    prune as their rows: from `from` up to `to` plus the slack, not cut at `to`."""
    row = {"internal_kind": "", "_first_trace": "t1", "_last_trace": "t1", "_root_name": "",
           "_has_content": 1, "subject_id": "", "metadata": "{}"}
    fake = _CH(first_rows=[row])

    async def _get():
        return fake

    monkeypatch.setattr(ch, "get_async_client", _get)
    await ch.sessions_overview("p", 10, 0, from_ts="2026-01-01", to_ts="2026-01-02")
    text_sql = fake.sql[1]
    assert "PREWHERE trace_id IN {ids:Array(String)}" in text_sql
    assert "AND start_time >= parseDateTimeBestEffort({from:String})" in text_sql
    assert f"start_time < (parseDateTimeBestEffort({{to:String}})) + {SLACK}" in text_sql
    assert "start_time < parseDateTimeBestEffort({to:String})" not in text_sql


async def test_ch_traces_list_with_only_an_end(ch_sql):
    await ch.sessions_overview("p", 10, 0, to_ts="2026-01-02", count_only=True)
    sql = ch_sql[0]
    assert "HAVING min(start_time) < parseDateTimeBestEffort({to:String})" in sql
    assert "start_time >= (" not in sql  # nothing before an absent `from` to look back from


# ── Postgres, one read at a time ─────────────────────────────────────────────


async def test_pg_traces_in_window(pg_sql):
    await pg.traces_in_window("p", 7)
    assert "ts_min >= now() - make_interval(days => :d)" in pg_sql[0]


async def test_pg_monitor_failure_samples_count_by_last_activity(pg_sql):
    await pg.trace_failure_samples_in_window("p", 15, ["adv"])
    assert "ts_max >= now() - make_interval(mins => :w)" in pg_sql[0]
    assert "ts_min" not in pg_sql[0]
    assert "name <> ALL(:adv)" in pg_sql[0]  # verdict policy untouched
    assert "internal_kind = ''" in pg_sql[0]  # `_REAL` untouched


async def test_pg_traces_list(pg_sql):
    await pg.sessions_overview("p", 10, 0, from_ts="2026-01-01", to_ts="2026-01-02", count_only=True)
    assert "tr.ts_min >= CAST(CAST(:from AS text) AS timestamptz)" in pg_sql[0]
    assert "tr.ts_min < CAST(CAST(:to AS text) AS timestamptz)" in pg_sql[0]


async def test_pg_ops_metrics_span_reads_take_whole_started_traces(pg_sql):
    await pg.ops_metrics("p", 14)
    assert "ts_min >= now() - make_interval(days => :d)" in pg_sql[0]  # daily (unchanged)
    for sql in pg_sql[1:]:  # per model, slowest spans
        assert (
            "trace_id IN (SELECT trace_id FROM traces t WHERE t.project_id = :p "
            "AND t.ts_min >= now() - make_interval(days => :d))" in sql
        )


async def test_pg_daily_and_totals_were_already_on_ts_min(pg_sql):
    """Kept on the rule (they passed before this change too: Postgres dated these by `ts_min`)."""
    await pg.daily_trace_failures("p", 14)
    await pg.trace_failure_totals("p", 14)
    assert all("ts_min >= now() - make_interval(days => :d)" in sql for sql in pg_sql)


async def test_pg_score_monitor_agent_filter_only_attributes(pg_sql):
    await pg.score_samples_in_window("p", "quality", 15, "bot")
    sql = pg_sql[0]
    assert "start_time >= now() - make_interval(mins => 2 * :w)" in sql
    assert "coalesce(end_time, start_time)" not in sql
    assert "created_at >= now() - make_interval(mins => :w)" in sql


def test_both_stores_scan_the_same_number_of_monitor_windows():
    assert pg._MONITOR_SCAN == f"now() - make_interval(mins => {ch.MONITOR_SCAN_WINDOWS} * :w)"


def test_only_the_monitor_read_windows_on_the_trace_end():
    """`ts_max` (last activity) is the monitors' rule; everywhere else it is the old overlap rule."""
    src = Path(pg.__file__).read_text()
    hits = [m.start() for m in re.finditer(r"ts_max\s*>=", src)]
    assert len(hits) == 1
    owner = src.rfind("\nasync def ", 0, hits[0])
    assert src[owner:].startswith("\nasync def trace_failure_samples_in_window(")
