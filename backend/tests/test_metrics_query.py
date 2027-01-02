"""The dashboards' metrics query: what it refuses, what it counts, and that both stores agree.

The first half needs no infrastructure. The second runs the same traffic through real stores and
checks every measure against Trends and against each other. `TRACELY_TEST_PG_URL` and
`TRACELY_TEST_CH_URL` (`http://user:pass@host:port`) point at scratch servers. CI sets
only the Postgres one, so run the store comparison locally after changing a query.
"""

from __future__ import annotations

import asyncio
import itertools
import os
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import pytest
from pydantic import ValidationError

from tracely.domain.metrics import MEASURES, STARTER, MetricQuery, resolve_bucket, timeline
from tracely.infrastructure import spans
from tracely.infrastructure.clickhouse import async_reader as ch
from tracely.infrastructure.spans import metrics, reads

DIMENSIONS = ["agent", "environment", "version", "user", "model", "tool", "span_name"]
HOSTILE = [
    "x' OR 1=1 --", "'; DROP TABLE traces; --", "{p:String}", ":p", "\\", "\\' OR 1=1 --", '"', "%",
    "_", "a\tb\nc", "'||(SELECT 1)||'", "$1", "${jndi}", "é😀", "]) OR has([",
]


def q(measure="traces", **kw) -> MetricQuery:
    return MetricQuery.model_validate({"measure": measure, **kw})


# ── what is refused ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("body", [
    {"measure": "count(*)"},
    {"measure": "traces; DROP TABLE traces"},
    {"measure": "traces", "aggregation": "sum(cost)"},
    {"measure": "traces", "aggregation": "p95"},
    {"measure": "latency", "aggregation": "sum"},
    {"measure": "traces", "bucket": "day')) --"},
    {"measure": "traces", "group_by": [{"dimension": "project_id"}]},
    {"measure": "traces", "group_by": [{"dimension": "internal_kind"}]},
    {"measure": "traces", "group_by": [{"dimension": "agent_id, project_id"}]},
    {"measure": "traces", "group_by": [{"dimension": "metadata"}]},
    {"measure": "traces", "group_by": [{"dimension": "agent", "key": "x"}]},
    {"measure": "traces", "group_by": [{"dimension": "metadata", "key": "a\x00"}]},
    {"measure": "traces", "group_by": [{"dimension": "evaluator"}]},
    {"measure": "traces", "group_by": [{"dimension": d} for d in ("agent", "model", "user")]},
    {"measure": "traces", "group_by": [{"dimension": "agent"}] * 2},
    {"measure": "traces", "filters": [{"dimension": "agent", "op": "= '' OR 1=1", "values": ["a"]}]},
    {"measure": "traces", "filters": [{"dimension": "agent", "values": []}]},
    {"measure": "traces", "filters": [{"dimension": "agent", "values": ["a\x00"]}]},
    {"measure": "traces", "filters": [{"dimension": "agent", "values": ["\ud800"]}]},
    {"measure": "traces", "filters": [{"dimension": "agent", "values": ["a"] * 21}]},
    {"measure": "traces", "filters": [{"dimension": "agent", "op": "contains", "values": [""]}]},
    {"measure": "traces", "filters": [{"dimension": "agent", "op": "contains", "values": ["a"]}]},
    {"measure": "traces", "limit": 51},
    {"measure": "traces", "bucket": "day", "group_by": [{"dimension": "agent"}], "limit": 21},
    {"measure": "traces", "project_id": "other"},
    {"measure": "traces", "sql": "SELECT 1"},
])
def test_only_the_allowlist_is_accepted(body):
    with pytest.raises(ValidationError):
        MetricQuery.model_validate(body)


def _statements(query, bucket):
    for build in ("total", "top", "series"):
        builder = metrics._Builder(query, bucket)
        args = [[tuple("g" * len(query.group_by))]] if build == "series" else []
        if build != "top" or query.group_by:
            yield getattr(builder, build)(*args), builder.params


@pytest.mark.parametrize("postgres", [True, False])
def test_values_are_bound_and_every_scan_is_scoped(monkeypatch, postgres):
    """No caller text in any statement. Every table read names the project and hides our own runs."""
    monkeypatch.setattr(spans, "POSTGRES", postgres)
    for measure, dimension in itertools.product(MEASURES, [*DIMENSIONS, "metadata"]):
        mark = "zz'hostile"
        x = {"dimension": dimension, **({"key": mark} if dimension == "metadata" else {})}
        query = q(measure, bucket="day", group_by=[x], filters=[
            {**x, "op": "is_not", "values": [mark, ""]}, {**x, "op": "is" if dimension in ("agent", "version") else "contains", "values": [mark]}])
        for sql, params in _statements(query, "day"):
            assert "hostile" not in sql
            assert any("hostile" in str(v) for v in params.values())
            project = ":p" if postgres else "{p:String}"
            tables = re.findall(r"FROM (events|scores|traces)\b", sql)
            assert tables and sql.count(f"project_id = {project}") + sql.count(
                "e.project_id = t.project_id") >= len(tables)
            assert "internal_kind = ''" in sql
            if not postgres:
                assert len(re.findall(r"FROM (?:events|scores) FINAL", sql)) == len(tables)
            if measure == "failure_rate":
                assert (reads._FAILING if postgres else ch._FAILING) in sql


def test_time_is_bounded():
    now = datetime(2026, 5, 6, 10, 30, tzinfo=UTC)
    assert resolve_bucket("auto", now - timedelta(days=1), now) == "hour"
    assert resolve_bucket("auto", now - timedelta(days=90), now) == "day"
    with pytest.raises(ValueError, match="14 days"):
        resolve_bucket("hour", now - timedelta(days=15), now)
    assert len(timeline("hour", now - timedelta(days=14), now)) == 337
    assert timeline("week", now, now + timedelta(days=7)) == [
        datetime(2026, 5, 4, tzinfo=UTC), datetime(2026, 5, 11, tzinfo=UTC)]


def test_the_starter_is_valid():
    assert len(STARTER.charts) == 8


# ── real stores ───────────────────────────────────────────────────────────────

PG_URL, CH_URL = os.environ.get("TRACELY_TEST_PG_URL", ""), os.environ.get("TRACELY_TEST_CH_URL", "")
P = "p-metrics"
NOW = datetime.now(UTC).replace(microsecond=0)
WINDOW = (NOW - timedelta(days=10), NOW)
ADVISORY = ["advice"]


@pytest.fixture(scope="module")
def pg_store():
    if not PG_URL:
        pytest.skip("TRACELY_TEST_PG_URL not set")
    from sqlalchemy import create_engine, text
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool
    from test_span_store_pg import _load_upgrade_sql

    from tracely.infrastructure.spans import _pg, writer
    from tracely.infrastructure.spans.score_writer import ScoreWriter

    base = PG_URL.split("://", 1)[1]
    sync = create_engine(f"postgresql+psycopg://{base}", poolclass=NullPool)
    with sync.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS traces, scores, events"))
        for statement in _load_upgrade_sql():
            conn.execute(text(statement))
    old = _pg.SYNC, _pg.ASYNC
    _pg.SYNC = sync
    _pg.ASYNC = create_async_engine(f"postgresql+asyncpg://{base}", poolclass=NullPool)
    _fill(writer.insert_events, ScoreWriter())
    yield True
    _pg.SYNC, _pg.ASYNC = old


@pytest.fixture(scope="module")
def ch_store():
    if not CH_URL:
        pytest.skip("TRACELY_TEST_CH_URL not set")
    from tracely.config import settings
    from tracely.infrastructure.clickhouse import migrations
    from tracely.infrastructure.clickhouse.client import get_client, insert_rows
    from tracely.infrastructure.clickhouse.events_schema import EVENT_COLUMNS, to_rows
    from tracely.infrastructure.clickhouse.score_writer import ScoreWriter

    url = urlsplit(CH_URL)
    new = {"clickhouse_host": url.hostname, "clickhouse_port": url.port or 8123,
           "clickhouse_user": url.username or "default", "clickhouse_password": url.password or "",
           "clickhouse_database": "tracely_metrics_test"}
    old = {k: getattr(settings, k) for k in new}
    for k, v in new.items():
        setattr(settings, k, v)
    admin = get_client(database="default")
    admin.command("DROP DATABASE IF EXISTS tracely_metrics_test")
    admin.command("CREATE DATABASE tracely_metrics_test")
    client = get_client()
    for path in sorted(migrations.MIGRATIONS_DIR.glob("*.up.sql")):
        client.command(path.read_text())
    _fill(lambda events: insert_rows(client, "events", EVENT_COLUMNS, to_rows(events)), ScoreWriter(client))
    yield False
    admin.command("DROP DATABASE tracely_metrics_test")
    for k, v in old.items():
        setattr(settings, k, v)


@pytest.fixture(params=["pg_store", "ch_store"])
def store(request, monkeypatch):
    monkeypatch.setattr(spans, "POSTGRES", request.getfixturevalue(request.param))
    return reads if spans.POSTGRES else ch


class _Grade:
    def __init__(self, name, verdict, level="TRACE", value=None):
        self.name, self.verdict, self.level, self.data_type = name, verdict, level, "NUMERIC"
        self.value = value if value is not None else (1.0 if verdict == "PASS" else 0.0)
        self.string_value = self.target_span_id = self.comment = ""
        self.usage = None


def _fill(insert, scores):
    """20 traces over 10 days, with every awkward case: a trace crossing midnight and the window
    edge, two models in one trace, an unpriced call, a reported zero, mixed versions, hostile
    names, an internal run, another project, and a grade whose trace is out of the window."""

    def span(trace, sid, at, project=P, **kw):
        return {"project_id": project, "trace_id": trace, "span_id": sid, "start_time": at,
                "end_time": at + timedelta(milliseconds=kw.pop("ms", 100)), "name": "run", "type": "CHAIN", **kw}

    events = []
    for i in range(20):
        t, at = f"T{i:02}", WINDOW[0] + timedelta(hours=1 + 11 * i, minutes=i)
        agent = "ab"[i % 2]
        meta = {"tracely.metadata.tenant": HOSTILE[i % len(HOSTILE)]} if i % 4 else {}
        events += [
            span(t, "root", at, ms=1000 + 137 * i, is_app_root=True, agent_id=agent, metadata=meta,
                 env="staging" if i % 5 == 0 else "prod", user_id=f"u{i % 3}" if i % 3 else "",
                 agent_version_id=f"v{i % 4}", conversation_id=f"C{i // 3}",
                 level="ERROR" if i % 6 == 0 else "DEFAULT"),
            span(t, "llm", at + timedelta(milliseconds=5), ms=300 + 10 * i, parent_span_id="root", name="chat",
                 type="GENERATION", model_id=f"m{i % 3}", agent_id="child", agent_version_id="c1",
                 usage_details={"input": 100 + i, "output": 10}, cost_details={"input": 0.25 * i} if i % 4 else {}),
            span(t, "tool", at + timedelta(milliseconds=400), ms=50 + i, parent_span_id="root",
                 name=HOSTILE[i % 3], type="TOOL"),
        ]
        if i % 5 == 0:
            events.append(span(t, "llm2", at + timedelta(hours=14), parent_span_id="root", name="chat",
                               type="GENERATION", model_id="m9", usage_details={"input": 7},
                               cost_details={"reported": 0.0}))
        if i == 7:  # two versions of the trace's own agent
            events.append(span(t, "sub", at, parent_span_id="root", agent_id=agent, agent_version_id="v9"))
    events += [
        span("EARLY", "r", WINDOW[0] - timedelta(minutes=30), is_app_root=True, agent_id="a"),
        span("EARLY", "late", WINDOW[0] + timedelta(minutes=30), parent_span_id="r", model_id="m0",
             type="GENERATION", usage_details={"input": 99999}),
        span("EVAL", "r", NOW - timedelta(days=1), internal_kind="eval", agent_id="a", model_id="judge",
             usage_details={"input": 5555}),
        span("OTHER", "r", NOW - timedelta(days=1), project="p-other", agent_id="a", model_id="m0"),
    ]
    insert(events)
    for i in range(20):
        scores.write_eval_scores(P, f"T{i:02}", "", [
            _Grade("quality", "FAIL" if i % 4 == 1 else "PASS", value=i / 20),
            _Grade("advice", "FAIL" if i % 2 else "PASS"),
            _Grade("broken", "ERROR"),
        ], f"C{i // 3}")
    for c in range(7):
        scores.write_eval_scores(P, f"T{min(3 * c + 1, 19):02}", "", [
            _Grade("goal", "FAIL" if c % 3 == 0 else "PASS", "CONVERSATION")], f"C{c}")
    scores.write_eval_scores(P, "EARLY", "", [_Grade("quality", "FAIL")])
    scores.write_eval_scores(P, "EVAL", "", [_Grade("quality", "FAIL")])
    scores.write_eval_scores("p-other", "OTHER", "", [_Grade("quality", "FAIL")])


async def ask(query, project=P, window=WINDOW, bucket=None):
    return await metrics.query(project, query, window, bucket or query.bucket, ADVISORY)


async def test_numbers_agree_with_trends(store):
    days, totals = (await store.daily_trace_failures(P, 10, ADVISORY, window=WINDOW),
                    await store.trace_failure_totals(P, 10, ADVISORY, window=WINDOW))
    ops = await store.ops_metrics(P, 10, window=WINDOW)
    assert totals == (20, 5)

    rate = await ask(q("failure_rate", bucket="day"))
    assert rate["total"] == {"value": totals[1] / totals[0], "samples": totals[0]}
    points = rate["series"][0]["points"]
    assert {at.date().isoformat(): (p["samples"], round(p["value"] * p["samples"])) for at, p in points.items()} == {
        d["date"]: (d["traces"], d["failures"]) for d in days}

    for query, key in [
        (q("latency"), "p50"), (q("latency", aggregation="p95"), "p95"), (q("latency", aggregation="p99"), "p99"),
        (q("tokens"), "tokens"), (q("cost"), "cost"), (q("traces"), "traces"),
    ]:
        daily = await ask(query.model_copy(update={"bucket": "day"}))
        assert daily["total"]["value"] == pytest.approx(ops["summary"][key], abs=1)
        for row in ops["daily"]:
            point = daily["series"][0]["points"][datetime.fromisoformat(row["date"]).replace(tzinfo=UTC)]
            if point["value"] is not None:  # a day with only unpriced calls: Trends says 0, we say unknown
                assert point["value"] == pytest.approx(row[key], abs=1)
    errors = await ask(q("error_rate"))
    assert errors["total"]["value"] == ops["summary"]["errors"] / 20

    agents = await ask(q("failure_rate", group_by=[{"dimension": "agent"}]))
    got = {s["group"][0]: s["value"] for s in agents["series"]}
    assert got == {"a": 0.0, "b": 0.5}


async def test_unpriced_is_not_zero(store):
    by_model = await ask(q("cost", group_by=[{"dimension": "model"}]))
    rows = {s["group"][0]: s for s in by_model["series"]}
    assert rows["m9"]["value"] == 0 and rows["m9"]["unpriced"] == 0  # reported as free
    assert by_model["total"]["unpriced"] == 5
    only = await ask(q("cost", bucket="day", filters=[
        {"dimension": "model", "values": ["m0"]}, {"dimension": "user", "values": [""]},
        {"dimension": "version", "values": ["v0"]}]))
    assert only["total"]["samples"] == only["total"]["unpriced"] == 2
    assert only["total"]["value"] is None
    assert all(p["value"] is None for p in only["series"][0]["points"].values())
    nothing = await ask(q("cost", filters=[{"dimension": "agent", "values": ["nobody"]}]))
    assert nothing["total"] == {"value": 0.0, "samples": 0, "unpriced": 0}


async def test_projects_and_internal_runs_stay_out(store):
    for measure in ("traces", "spans", "tokens", "score"):
        mine = await ask(q(measure, group_by=[{"dimension": "model"}]))
        assert "judge" not in {s["group"][0] for s in mine["series"]}
    assert (await ask(q("traces"), project="p-other"))["total"]["value"] == 1
    assert (await ask(q("traces"), project="nobody"))["total"]["value"] == 0
    assert (await ask(q("spans")))["total"]["value"] == 20 * 3 + 4 + 1


async def test_groups_fold_into_other_without_counting_twice(store):
    full = await ask(q("traces", group_by=[{"dimension": "model"}]))
    assert {s["group"][0]: s["value"] for s in full["series"]} == {"m0": 7, "m1": 7, "m2": 6, "m9": 4}
    assert full["total"]["value"] == 20
    # T00 used m0 and m9. m0 is shown, m1, m2 and m9 fold: 20 - 7 + (T00 and T15 also used m9).
    folded = await ask(q("traces", bucket="day", group_by=[{"dimension": "model"}], limit=1))
    top, other = folded["series"]
    assert (top["group"], top["value"], folded["groups"]) == (("m0",), 7, 4)
    assert other["other"] and other["value"] == 15
    assert sum(p["value"] for p in other["points"].values()) == 15
    spread = await ask(q("span_latency", aggregation="p95", group_by=[{"dimension": "tool"}], limit=1))
    assert [s["other"] for s in spread["series"]] == [False, True]


async def test_filters_mean_the_whole_trace(store):
    async def count(**f):
        return (await ask(q("traces", filters=[f])))["total"]["value"]

    assert await count(dimension="model", values=["m9"]) == 4
    assert await count(dimension="model", op="is_not", values=["m9"]) == 16
    assert await count(dimension="tool", op="is_not", values=[""]) == 20
    assert await count(dimension="tool", values=[""]) == 0
    assert await count(dimension="model", op="contains", values=["M"]) == 20
    assert await count(dimension="user", values=[""]) == 7
    assert await count(dimension="version", values=[""]) == 1
    assert await count(dimension="environment", values=["staging", "nope"]) == 4


async def test_grades_follow_their_trace(store):
    goal = await ask(q("evaluator_fail_rate", group_by=[{"dimension": "evaluator"}]))
    rows = {s["group"][0]: (s["samples"], s["value"]) for s in goal["series"]}
    assert rows == {"quality": (20, 0.25), "advice": (20, 0.5), "goal": (7, pytest.approx(3 / 7))}
    score = await ask(q("score", filters=[{"dimension": "evaluator", "values": ["quality"]}]))
    assert score["total"] == {"value": pytest.approx(0.475), "samples": 20}


@pytest.mark.parametrize("value", HOSTILE)
async def test_hostile_values_are_only_ever_data(store, value):
    expected = sum(HOSTILE[i % len(HOSTILE)] == value for i in range(20) if i % 4)
    tenant = {"dimension": "metadata", "key": "tenant"}
    for op, want in (("is", expected), ("is_not", 20 - expected)):
        got = await ask(q("traces", filters=[{**tenant, "op": op, "values": [value]}]))
        assert got["total"]["value"] == want
    found = sum(value.lower() in HOSTILE[i % len(HOSTILE)].lower() for i in range(20) if i % 4)
    got = await ask(q("traces", filters=[{**tenant, "op": "contains", "values": [value]}]))
    assert got["total"]["value"] == found
    grouped = await ask(q("traces", group_by=[{"dimension": "metadata", "key": value}]))
    assert [(s["group"], s["value"]) for s in grouped["series"]] == [(("",), 20)]
    # as a group value it makes the round trip back into the second query's parameters
    top = await ask(q("traces", bucket="day", group_by=[tenant, {"dimension": "agent"}], limit=20))
    assert sum(s["value"] for s in top["series"]) == 20


async def test_a_slow_query_is_reported(store, monkeypatch):
    slow = "SELECT pg_sleep(3)" if spans.POSTGRES else "SELECT sum(sleepEachRow(0.5)) FROM numbers(20) SETTINGS max_block_size=1"
    monkeypatch.setattr(metrics, "QUERY_TIMEOUT_S", 1)
    with pytest.raises(metrics.MetricsTooSlow):
        await metrics._run(slow, {})


async def test_both_stores_return_the_same(pg_store, ch_store, monkeypatch):
    groupings = [[], *[[{"dimension": d}] for d in DIMENSIONS], [{"dimension": "metadata", "key": "tenant"}],
                 [{"dimension": "model"}, {"dimension": "tool"}], [{"dimension": "agent"}, {"dimension": "version"}]]
    queries = []
    for measure, (grain, _, aggregations) in MEASURES.items():
        extra = [[{"dimension": "evaluator"}, {"dimension": "model"}]] if grain == "score" else []
        for n, group_by in enumerate(groupings + extra):
            queries.append(q(
                measure, aggregation=aggregations[n % len(aggregations)], group_by=group_by, limit=2 + n % 3,
                bucket=["day", "none", "week"][n % 3],
                filters=[{"dimension": "span_name", "op": "is_not", "values": ["nope"]}] if n % 2 else []))
    answers = []
    for postgres in (True, False):
        monkeypatch.setattr(spans, "POSTGRES", postgres)
        answers.append(await asyncio.gather(*(ask(query) for query in queries)))
    for query, one, two in zip(queries, *answers):
        assert _flat(one) == pytest.approx(_flat(two), rel=1e-9, abs=1e-9), query


def _flat(answer):
    """One number per cell, so the two can be compared approximately."""
    out = {"groups": answer["groups"]}
    for n, s in enumerate([{"group": "total", "other": False, "points": {}, **answer["total"]}, *answer["series"]]):
        for at, cell in [("whole", s), *s["points"].items()]:
            for k in ("value", "samples", "unpriced"):
                v = cell.get(k)
                out[(n, str(s["group"]), s["other"], str(at), k)] = -1 if v is None else v
    return out
