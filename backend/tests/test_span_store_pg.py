"""The Postgres span store against a real Postgres: write path, the `traces` rollup, the verdict
policy and the readers' shapes. ClickHouse-vs-Postgres parity is what
`python -m tracely.infrastructure.spans.copy --verify-only` proves on real data; this pins the rules.

Needs a scratch database — `TRACELY_TEST_PG_URL=postgresql://user:pass@host:5432/db` (CI sets it);
skipped otherwise, so the local suite stays infra-free. The tables are dropped and recreated.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest

URL = os.environ.get("TRACELY_TEST_PG_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="TRACELY_TEST_PG_URL not set")

P = "p-test"
NOW = datetime.now(timezone.utc).replace(microsecond=0)


@pytest.fixture(scope="module")
def store():
    from sqlalchemy import create_engine, text
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from tracely.infrastructure.spans import _pg

    base = URL.split("://", 1)[1]
    sync = create_engine(f"postgresql+psycopg://{base}", poolclass=NullPool)
    with sync.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS traces, scores, events"))
        for statement in _load_upgrade_sql():
            conn.execute(text(statement))
    old = _pg.SYNC, _pg.ASYNC
    # NullPool: every pytest-asyncio test runs its own loop, and asyncpg connections are loop-bound
    _pg.SYNC = sync
    _pg.ASYNC = create_async_engine(f"postgresql+asyncpg://{base}", poolclass=NullPool)
    try:
        yield _pg
    finally:
        _pg.SYNC, _pg.ASYNC = old


# Migrations after 0040 that change the span-store tables, oldest first. One that is missing here
# leaves this schema behind the store, which then writes a column the tables do not have.
_LATER_MIGRATIONS = ("0043_trace_cache_tokens.py",)


def _load_upgrade_sql() -> list[str]:
    """The span-store DDL as the migrations apply it (0040 creates the tables, later ones alter
    them), without needing Alembic's runtime."""
    import ast
    from pathlib import Path

    versions = Path(__file__).resolve().parents[1] / "migrations" / "versions"
    tree = ast.parse((versions / "0040_span_store.py").read_text())
    env: dict = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") in ("_T", "UPGRADE"):
            exec(compile(ast.Module([node], []), "0040", "exec"), env)  # noqa: S102
    statements = [env["UPGRADE"]]
    for name in _LATER_MIGRATIONS:
        upgrade = next(
            node
            for node in ast.parse((versions / name).read_text()).body
            if isinstance(node, ast.FunctionDef) and node.name == "upgrade"
        )
        # every `op.execute("...")` of upgrade(), in the order it runs them
        executed = [
            ast.literal_eval(stmt.value.args[0])
            for stmt in upgrade.body
            if isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Call)
            and getattr(stmt.value.func, "attr", "") == "execute"
        ]
        if not executed:
            raise AssertionError(f"{name}: upgrade() has no op.execute(<literal SQL>) to read")
        statements += executed
    return statements


def _span(trace, span, **kw):
    ev = dict(project_id=P, trace_id=trace, span_id=span, start_time=NOW, name="s", type="SPAN")
    ev.update(kw)
    return ev


class _Res:
    def __init__(self, name, verdict, level="TRACE"):
        self.name, self.level, self.verdict, self.data_type = name, level, verdict, "BOOLEAN"
        self.value, self.string_value, self.target_span_id, self.comment, self.usage = (
            0.0,
            "",
            "",
            "",
            None,
        )


def _seed(store):
    from tracely.infrastructure.spans import pg_deletes, writer
    from tracely.infrastructure.spans.score_writer import ScoreWriter

    pg_deletes.delete_project_rows(P)
    # T1: a two-turn conversation's first turn, a normal root + a GENERATION delivered late
    writer.insert_events(
        [
            _span(
                "T1",
                "r",
                name="agent.run",
                type="CHAIN",
                input="refund please",
                end_time=NOW + timedelta(seconds=2),
                is_app_root=True,
                agent_id="a",
                conversation_id="C",
                metadata={"tracely.metadata.customer": "acme"},
            )
        ]
    )
    gen = _span(
        "T1",
        "g",
        parent_span_id="r",
        type="GENERATION",
        model_id="m",
        input="",
        output="sure",
        start_time=NOW + timedelta(milliseconds=10),
        end_time=NOW + timedelta(seconds=1),
        step_name="judge",
        usage_details={"input": 10, "output": 5},
        cost_details={"input": 0.25},
    )
    writer.insert_events([gen, gen])  # late + duplicated inside one batch
    # T2: second turn, ROOTLESS (driven through traceparent): app-root span only, an error
    writer.insert_events(
        [
            _span(
                "T2",
                "x",
                parent_span_id="ext",
                is_app_root=True,
                agent_id="a",
                conversation_id="C",
                input="thanks",
                level="ERROR",
                status_message="ValueError: kaboom",
                start_time=NOW + timedelta(minutes=1),
            )
        ]
    )
    # T3: Tracely's own eval run — never listed
    writer.insert_events([_span("T3", "e", internal_kind="eval", input="judge prompt")])
    sw = ScoreWriter()
    sw.write_eval_scores(
        P, "T1", "T1", [_Res("tool_ok", "FAIL"), _Res("quality", "FAIL")], thread_id="C"
    )
    sw.write_eval_scores(
        P, "T1", "T1", [_Res("tool_ok", "FAIL")], thread_id="C"
    )  # re-grade: same id


def test_rollup_recomputes_from_spans(store):
    _seed(store)
    rows = {
        r["trace_id"]: r
        for r in store.query("SELECT * FROM traces WHERE project_id = :p", {"p": P})
    }
    t1, t2 = rows["T1"], rows["T2"]
    assert (t1["spans"], t1["tokens"], t1["model_id"], t1["thread_id"]) == (2, 15, "m", "C")
    assert t1["cost"] == pytest.approx(0.25) and t1["latency_ms"] == 2000
    assert (t1["root_input"], t1["has_input"], t1["has_output"]) == ("refund please", True, False)
    assert t1["metadata"] == {"tracely.metadata.customer": "acme"}
    # no parentless span: the app-root span is the root (the case `_TRACE_AGENT` exists for)
    assert (t2["root_input"], t2["agent_id"], t2["has_error"], t2["first_error"]) == (
        "thanks",
        "a",
        True,
        "ValueError: kaboom",
    )
    # '' is stored as NULL, so `has_input` never reads text
    assert store.query_rows("SELECT input IS NULL FROM events WHERE span_id = 'g'")[0][0] is True
    assert (
        store.query_rows("SELECT count(*) FROM scores WHERE project_id = :p", {"p": P})[0][0] == 2
    )


async def test_readers_apply_the_verdict_policy_and_hide_internal_runs(store):
    from tracely.infrastructure.spans import reads

    _seed(store)
    stats = await reads.stats_counts(P)
    assert stats == {"traces": 2, "spans": 3, "failing_traces": 1, "auto_failures": 1}
    # both FAILs advisory -> nothing fails (`name <> ALL(:adv)`), an empty list excludes nothing
    assert (await reads.stats_counts(P, ["tool_ok", "quality"]))["auto_failures"] == 0
    page = await reads.sessions_overview(P, 50, 0)
    assert [r["thread"] for r in page] == ["C"]
    th = page[0]
    assert (th["turns"], th["failing"], th["first_input"], th["metadata"]) == (
        2,
        1,
        "refund please",
        {"customer": "acme"},
    )
    assert (
        isinstance(th["last_ts"], datetime) and th["last_ts"].tzinfo is None
    )  # naive UTC, like ClickHouse
    assert await reads.sessions_overview(P, 50, 0, count_only=True) == 1
    assert await reads.sessions_overview(P, 50, 0, include_internal=True, count_only=True) == 2
    assert await reads.sessions_overview(P, 50, 0, q="REFUND", count_only=True) == 1
    assert (
        await reads.sessions_overview(P, 50, 0, q="100%", count_only=True) == 0
    )  # wildcard escaped
    turns = await reads.session_turns(P, "C")
    assert [(t["trace_id"], t["failing"]) for t in turns] == [("T1", 1), ("T2", 0)]
    assert [s["span_id"] for s in await reads.trace_spans(P, "T1")] == ["r", "g"]
    assert await reads.thread_turn_count(P, "C") == 2
    ops = await reads.ops_metrics(P, 30)
    assert ops["summary"]["traces"] == 2 and ops["models"][0]["model"] == "m"


async def test_agent_metrics_use_whole_traces_and_online_scores(store):
    from tracely.infrastructure.spans import reads, writer

    _seed(store)
    writer.insert_events([
        _span("old", "o", agent_id="a", start_time=NOW - timedelta(days=30)),
        _span("internal", "i", agent_id="a", internal_kind="sim"),
        _span("other", "b", agent_id="b", usage_details={"input": 42}),
    ])
    first, second = await reads.agent_metrics(P, 14)
    assert (first["agent_id"], first["traces"], first["tokens"]) == ("a", 2, 15)
    assert (first["failures"], first["errors"]) == (1, 1)
    assert (second["agent_id"], second["traces"], second["tokens"]) == ("b", 1, 42)
    advisory = await reads.agent_metrics(P, 14, ["quality", "tool_ok"])
    assert advisory[0]["failures"] == 0


async def test_trend_totals_cover_only_the_window(store):
    from tracely.infrastructure.spans import reads, writer

    _seed(store)
    writer.insert_events([_span("T9", "o", input="old", start_time=NOW - timedelta(days=30))])
    assert await reads.trace_failure_totals(P, 14) == (2, 1)
    assert await reads.trace_failure_totals(P, 60) == (3, 1)


async def test_a_trace_belongs_to_the_window_it_started_in(store):
    """Started three days ago, still active now: in the 7-day window, not the 1-day one — and
    listed whole (both turns' spans) when its start is in the window."""
    from tracely.infrastructure.spans import reads, writer

    _seed(store)
    writer.insert_events([
        _span("T8", "a", input="long job", start_time=NOW - timedelta(days=3)),
        _span("T8", "b", parent_span_id="a", start_time=NOW, usage_details={"input": 7}),
    ])
    assert await reads.traces_in_window(P, 1) == 2
    assert await reads.traces_in_window(P, 7) == 3
    since = (NOW - timedelta(days=4)).isoformat()
    rows = await reads.sessions_overview(P, 50, 0, from_ts=since)
    t8 = next(r for r in rows if r["thread"] == "T8")
    assert t8["tokens"] == 7  # inside the window: whole, its later span included
    recent = (NOW - timedelta(days=1)).isoformat()
    # straddles `from`: it started before the window, so it is not in it
    assert "T8" not in {r["thread"] for r in await reads.sessions_overview(P, 50, 0, from_ts=recent)}
    # straddles `to`: T1 starts before it and its GENERATION after it — still listed whole
    # (15 tokens); T2, the thread's second turn, starts a minute later and is outside.
    until = (NOW + timedelta(milliseconds=5)).isoformat()
    c = next(
        r for r in await reads.sessions_overview(P, 50, 0, from_ts=recent, to_ts=until)
        if r["thread"] == "C"
    )
    assert (c["turns"], c["tokens"]) == (1, 15)


async def test_a_monitor_counts_a_trace_by_its_last_activity(store):
    """60-minute monitor: counted when the trace's last activity is in the window, wherever it
    started; not when it ended before the window."""
    from tracely.infrastructure.spans import reads, writer

    _seed(store)  # T1, T2 start now: counted
    writer.insert_events([
        # started before the window, ended inside it
        _span("A", "a", input="long", start_time=NOW - timedelta(minutes=90),
              end_time=NOW - timedelta(minutes=5)),
        # started inside and still running: its latest span is the one that just ended
        _span("B", "b", input="running", start_time=NOW - timedelta(minutes=30),
              end_time=NOW - timedelta(minutes=20)),
        _span("B", "b2", parent_span_id="b", start_time=NOW - timedelta(minutes=1), end_time=NOW),
        # ended before the window
        _span("C", "c", input="old", start_time=NOW - timedelta(minutes=200),
              end_time=NOW - timedelta(minutes=120)),
    ])
    assert len(await reads.trace_failure_samples_in_window(P, 60, [])) == 4  # T1, T2, A, B
    # The trace-start rule still holds everywhere else: A started 90 minutes ago.
    assert await reads.traces_in_window(P, 1) == 5  # T1, T2, A, B, C all started in the day


async def test_a_fail_rate_monitor_leaves_out_judge_errors(store, monkeypatch):
    """5 judge calls failed, 2 FAIL, 3 PASS: the rate is 2 of 5, not 2 of 10."""
    from types import SimpleNamespace

    from tracely.domain.evaluation.evaluators.llm_judge import LLMJudgeEvaluator
    from tracely.domain.monitoring.conditions import evaluate_condition
    from tracely.infrastructure.spans import pg_deletes, reads
    from tracely.infrastructure.spans.score_writer import ScoreWriter
    from tracely.services import monitoring_service as ms

    pg_deletes.delete_project_rows("p-alert")
    error = LLMJudgeEvaluator()._error("test/model", RuntimeError("429"))
    error.name = "judge"
    results = [error] * 5 + [_Res("judge", "FAIL")] * 2 + [_Res("judge", "PASS")] * 3
    for i, result in enumerate(results):
        ScoreWriter().write_eval_scores("p-alert", f"t{i}", "", [result])
    monkeypatch.setattr(ms, "async_reader", reads)
    condition = dict(type="fail_rate_over", score_name="judge", threshold=0.3, min_samples=5)
    samples = await ms._samples_for(
        SimpleNamespace(project_id="p-alert", condition=condition, target_agent="")
    )
    assert len(samples) == 10
    verdict = evaluate_condition(condition, samples)
    assert (verdict.fires, verdict.score, verdict.sample_size) == (True, 0.4, 5)


def test_deletes_keep_the_rollup_in_step(store):
    from tracely.infrastructure.spans import pg_deletes, writer
    from tracely.infrastructure.spans.score_writer import ScoreWriter

    _seed(store)
    pg_deletes.delete_trace(P, "T1", ["other"])  # the root (no group) goes, the `judge` span stays
    assert store.query_rows("SELECT spans, root_input FROM traces WHERE trace_id = 'T1'")[0] == (
        1,
        None,
    )
    pg_deletes.delete_trace(P, "T1")
    assert store.query_rows("SELECT count(*) FROM traces WHERE trace_id = 'T1'")[0][0] == 0
    assert ScoreWriter().retract_eval_scores(P, ["quality"], trace_id="T1", keep_ids=set()) == 1
    writer.insert_events([_span("OLD", "o", start_time=NOW - timedelta(days=100))])
    assert pg_deletes.delete_expired([P], 90) == 1
    assert store.query_rows("SELECT count(*) FROM traces WHERE trace_id = 'OLD'")[0][0] == 0


def test_a_failed_regrade_keeps_the_fail(store):
    """The Postgres writer's upsert refuses to let an ERROR row replace a PASS/FAIL (H2)."""
    from tracely.infrastructure.spans.score_writer import ScoreWriter

    _seed(store)
    ScoreWriter().write_eval_scores(P, "T1", "T1", [_Res("tool_ok", "ERROR")], thread_id="C")
    ScoreWriter().write_eval_scores(P, "T1", "T1", [_Res("tool_ok", "SKIP")], thread_id="C")
    ScoreWriter().write_eval_scores(P, "T1", "T1", [_Res("fresh", "ERROR")], thread_id="C")
    got = dict(store.query_rows("SELECT name, verdict FROM scores WHERE trace_id = 'T1'"))
    assert got["tool_ok"] == "FAIL" and got["fresh"] == "ERROR"


@pytest.mark.parametrize("excluded", [True, False])
def test_ungraded_judge_survives_storage_and_blocks_empty_scenario(store, excluded):
    from tracely.domain.evaluation.evaluators.llm_judge import LLMJudgeEvaluator
    from tracely.domain.simulation import ScenarioOutcome, conversation_verdict, gate_verdict
    from tracely.infrastructure.spans.score_writer import ScoreWriter
    from tracely.infrastructure.spans.trace_reader import TraceReader

    judge = LLMJudgeEvaluator()
    result = judge._not_run("condition false") if excluded else judge._skipped(
        "context too large", has_fallback=False
    )
    result.name = "judge"
    tid = "excluded" if excluded else "overflow"
    ScoreWriter().write_eval_scores(P, tid, tid, [result])
    scores = TraceReader().scores_by_trace(P, [tid])[tid]
    verdict = conversation_verdict(scores, [])
    assert verdict == "UNGRADED"
    assert gate_verdict([ScenarioOutcome("s", "test", "c", [tid], verdict)])[0] == "NO_COVERAGE"


async def test_evaluator_cost_prices_each_model_and_ignores_ungraded_rows(store, monkeypatch):
    """A column that changed model, read back through the route. The newest row is a judge call
    that never ran: it has no usage, so it is neither a run nor the evaluator's latest model."""
    from tracely.api.routers import evaluators as router
    from tracely.infrastructure.llm import provider
    from tracely.infrastructure.spans import pg_deletes, reads
    from tracely.infrastructure.spans.score_writer import ScoreWriter

    prices = {
        "test/big": {"name": "B", "prompt_per_mtok": 4.0, "completion_per_mtok": 20.0},
        "test/small": {"name": "S", "prompt_per_mtok": 0.10, "completion_per_mtok": 0.50},
    }
    monkeypatch.setattr(provider, "_openrouter_models", lambda: prices)
    monkeypatch.setattr(provider, "_encrypted_key_for", lambda pid: None)
    monkeypatch.setattr(router, "async_reader", reads)

    pg_deletes.delete_project_rows("p-cost")
    writer = ScoreWriter()

    def grade(trace, model, tokens_in, tokens_out):
        result = _Res("judge", "PASS")
        result.usage = {
            "input_tokens": tokens_in,
            "output_tokens": tokens_out,
            "total_tokens": tokens_in + tokens_out,
            "model": model,
        }
        writer.write_eval_scores("p-cost", trace, trace, [result])

    grade("expired", "test/big", 10_000_000, 0)
    with store.SYNC.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE scores SET created_at = now() - interval '31 days' "
            "WHERE project_id = 'p-cost' AND trace_id = 'expired'"
        )
    grade("t1", "test/small", 10_000_000, 1_000_000)  # $1.00 + $0.50 = $1.50
    grade("t2", "test/big", 500_000, 50_000)  # $2.00 + $1.00 = $3.00
    changed = (await router.evaluator_cost(days=30, project_id="p-cost"))["evaluators"]
    writer.write_eval_scores("p-cost", "t3", "t3", [_Res("judge", "SKIP")])
    after_skip = (await router.evaluator_cost(days=30, project_id="p-cost"))["evaluators"]
    assert changed == {
        "judge": {
            "runs": 2,
            "input_tokens": 10_500_000,
            "output_tokens": 1_050_000,
            "total_tokens": 11_550_000,
            "cost_usd_cents": 450,
            "model": "test/big",
            "models": ["test/small", "test/big"],
        }
    }
    assert after_skip == changed


async def test_latest_ingestion_uses_write_time_and_excludes_synthetic_spans(store):
    from tracely.infrastructure.spans import reads, writer

    def event(t, offset, **kw):
        return _span(t, t, agent_id="agent", created_at=NOW + timedelta(seconds=offset), **kw)

    writer.insert_events([
        event("old", -1),
        event("latest", 0, start_time=NOW - timedelta(days=1), telemetry_sdk_version="1.2.3"),
        event("sample", 1, metadata={"tracely.sample": "True"}),
        event("demo", 2, env="demo"),
        event("internal", 3, internal_kind="ingestion_check"),
        event("simulation", 4, scope_name="tracely.simulation"),
        event("other", 5, project_id="other"),
    ])
    [row] = await reads.latest_ingestion(P, ["agent", "unknown"])
    assert row["trace_id"] == "latest"
    assert row["telemetry_sdk_version"] == "1.2.3"
    assert row["created_at"] == NOW.replace(tzinfo=None)
    assert not await reads.latest_ingestion(P, ["another"])


async def test_ingestion_probe_can_be_read_but_never_advances_activity(store, monkeypatch):
    import json

    from tracely.infrastructure.spans import reads, writer
    from tracely.otel import decode_request, events_from_request
    from tracely.services import ingestion_diagnostics as diagnostics

    monkeypatch.setattr(diagnostics, "async_reader", reads)
    tid, sid, payload = diagnostics.probe_payload()
    request = decode_request(json.dumps(payload).encode(), "application/json")
    writer.insert_events(events_from_request(request, "check-project"))
    assert await diagnostics.verify_probe("check-project", tid, sid) == "verified"
    assert await reads.latest_ingestion("check-project", [""]) == []
    assert not await reads.trace_spans("another-project", tid)


async def test_version_comparison_groups_whole_owned_traces_once(store):
    from tracely.infrastructure.spans import reads, writer
    from tracely.infrastructure.spans.score_writer import ScoreWriter

    def root(trace, version="v1", age=10, **kw):
        return _span(
            trace,
            "root",
            agent_id="writer",
            agent_version_id=version,
            start_time=NOW - timedelta(seconds=age),
            end_time=NOW - timedelta(seconds=age - 1),
            **kw,
        )

    writer.insert_events(
        [
            root("fail"),
            _span(
                "fail",
                "child",
                agent_id="other",
                agent_version_id="v2",
                parent_span_id="root",
                level="ERROR",
                start_time=NOW - timedelta(seconds=9),
                end_time=NOW - timedelta(seconds=7),
                usage_details={"input": 20},
                cost_details={"input": 0.005},
            ),
            root("pass", age=9, parent_span_id="external", is_app_root=True),
            root("ungraded", age=8, usage_details={"input": 50}),
            root("advisory", "v2"),
            root("untagged", ""),
            _span(
                "untagged", "child", agent_id="other", agent_version_id="v1", parent_span_id="root"
            ),
            root("ambiguous"),
            _span(
                "ambiguous",
                "child",
                agent_id="writer",
                agent_version_id="v2",
                parent_span_id="root",
            ),
            root("eval", internal_kind="eval"),
            root("old", age=25 * 3600),
            root("future", age=-3600),
            root("foreign", project_id="another"),
        ]
    )
    sw = ScoreWriter()
    for trace, verdict in [
        ("fail", "FAIL"),
        ("pass", "PASS"),
        ("ungraded", "SKIP"),
        ("advisory", "ERROR"),
    ]:
        sw.write_eval_scores(P, trace, trace, [_Res("check", verdict), _Res("quality", "FAIL")])
    sw.write_eval_scores("another", "pass", "pass", [_Res("check", "FAIL")])
    first, second = await reads.version_metrics(P, "writer", 1, ["quality"], ["pass", "foreign"])
    assert first == {
        "version_id": "v1",
        "traces": 3,
        "evaluated": 2,
        "failures": 1,
        "errors": 1,
        "p50": 1000,
        "p95": 2800,
        "tokens": 70,
        "priced": 1,
        "cost": pytest.approx(0.005),
        "latest_trace": "ungraded",
        "failing_trace": "fail",
        "candidates": ["pass"],
    }
    assert second["version_id"] == "v2" and second["traces"] == 1
    assert second["evaluated"] == second["failures"] == second["priced"] == 0
    assert second["failing_trace"] is second["cost"] is None


async def test_agent_alert_windows(store, monkeypatch):
    from tracely.infrastructure import spans
    from tracely.infrastructure.spans import monitor_metrics, writer
    from tracely.infrastructure.spans.score_writer import ScoreWriter

    monkeypatch.setattr(spans, "POSTGRES", True)

    def event(tid, age, **overrides):
        end = NOW - timedelta(minutes=age)
        row = _span(tid, "root", agent_id="watched", env="prod",
                    start_time=end - timedelta(seconds=2), end_time=end)
        return row | overrides

    writer.insert_events([
        event("now", 0), event("late", 21), event("past", 20),
        event("boundary", 10, cost_details={"input": 0.04}),
        event("unpriced", 2, usage_details={"input": 500}),
        event("other", 1, project_id="foreign"), event("internal", 1, internal_kind="eval"),
        event("sample", 1, metadata={"tracely.sample": "True"}),
        event("simulation", 1, scope_name="tracely.simulation"), event("stage", 1, env="stage"),
        event("child-only", 3, agent_id="elsewhere"),
        event("child-only", 2, span_id="child", parent_span_id="root"),
    ])
    sw = ScoreWriter()
    sw.write_eval_scores(P, "boundary", "", [_Res("check", "FAIL"), _Res("extra", "PASS")])
    sw.write_eval_scores(P, "unpriced", "", [_Res("advice", "FAIL"), _Res("error", "ERROR")])
    sw.write_eval_scores("foreign", "unpriced", "", [_Res("check", "FAIL")])
    current, previous = await monitor_metrics.windows(P, "watched", NOW, 10, ["advice"])
    assert current == dict(count=2, latency_ms=2000, cost_usd=0.04, priced=1, graded=1, failed=1)
    assert previous == dict(count=1, latency_ms=2000, cost_usd=0, priced=0, graded=0, failed=0)


async def test_agent_cost_alert_skips_calls_without_usage(store, monkeypatch):
    from tracely.domain.monitoring.agent_health import spike
    from tracely.infrastructure import spans
    from tracely.infrastructure.spans import monitor_metrics, writer

    monkeypatch.setattr(spans, "POSTGRES", True)
    billed = dict(model_id="m", usage_details={"output": 100}, cost_details={"output": 0.10})
    no_usage = dict(model_id="m")  # a streamed answer without `include_usage`

    def traces(agent, age, count, answer):
        end = NOW - timedelta(minutes=age)
        base = dict(project_id="cost-alert", agent_id=agent, env="prod",
                    start_time=end - timedelta(seconds=2), end_time=end)
        for i in range(count):
            tid = f"{agent}-{age}-{i}"
            yield _span(tid, "planner", model_id="m", usage_details={"input": 100},
                        cost_details={"input": 0.02}, **base)
            yield _span(tid, "answer", parent_span_id="planner", **base, **answer)

    writer.insert_events([
        *traces("late-usage", 15, 20, no_usage), *traces("late-usage", 5, 20, billed),
        *traces("mixed", 15, 15, no_usage), *traces("mixed", 14, 5, billed),
        *traces("tool", 5, 5, {}),
        *traces("no-model", 5, 5, dict(usage_details={"output": 100})),
    ])

    async def windows(agent):
        return await monitor_metrics.windows("cost-alert", agent, NOW, 10, [])

    current, previous = await windows("late-usage")
    assert (current["priced"], current["cost_usd"]) == (20, pytest.approx(0.12))
    assert (previous["count"], previous["priced"], previous["cost_usd"]) == (20, 0, 0)
    rule = dict(type="cost_spike", threshold=0.5, min_samples=5, window_minutes=10)
    verdict = spike(rule, current, previous, None).verdict
    assert not verdict.fires and verdict.skipped_reason == "min_samples_unmet"

    _, mixed = await windows("mixed")
    assert (mixed["count"], mixed["priced"], mixed["cost_usd"]) == (20, 5, pytest.approx(0.12))
    tool, _ = await windows("tool")  # a span without a model has nothing to price
    assert (tool["priced"], tool["cost_usd"]) == (5, pytest.approx(0.02))
    no_model, _ = await windows("no-model")
    assert (no_model["count"], no_model["priced"]) == (5, 0)


async def test_application_cost_attribution_and_sample_exclusion(store, monkeypatch):
    from tracely.infrastructure import spans
    from tracely.infrastructure.spans import spending, writer

    monkeypatch.setattr(spans, "POSTGRES", True)
    def call(tid, **kw):
        return _span(tid, "child", model_id="m", project_id="costs", agent_id="caller",
                     parent_span_id="root", usage_details={"input": 22}, **kw)

    writer.insert_events([
        _span("real", "root", project_id="costs", agent_id="owner"),
        call("real", cost_details={"reported": 0.5}),
        call("sample", metadata={"tracely.sample": "True"}, cost_details={"input": 0.1}),
        call("internal", internal_kind="eval", cost_details={"reported": 100}),
        call("unknown"),
    ])
    rows, judges = await spending.usage(
        "costs", NOW - timedelta(days=1), NOW - timedelta(days=3), NOW + timedelta(seconds=1)
    )
    assert not judges
    assert sum(row["calls"] for row in rows) == 3
    assert sum(row["unpriced_calls"] for row in rows) == 1
    assert sum(row["reported_usd"] for row in rows if row["agent_id"] == "owner") == 0.5
    assert sum(row["estimated_usd"] for row in rows if row["monthly"]) == 0
    assert sum(row["estimated_usd"] for row in rows) == 0.1


async def test_investigation_aggregates_whole_traces_in_matching_windows(store, monkeypatch):
    from tracely.infrastructure import spans
    from tracely.infrastructure.spans import investigations, writer

    monkeypatch.setattr(spans, "POSTGRES", True)
    _seed(store)
    start, end = NOW, NOW + timedelta(minutes=2)
    writer.insert_events([
        _span("prior", "r", start_time=NOW - timedelta(days=1), agent_id="a", agent_version_id="v"),
        _span("prior", "g", start_time=NOW - timedelta(days=1), agent_id="b", agent_version_id="w",
              parent_span_id="r", model_id="one"),
        _span("prior", "g2", start_time=NOW - timedelta(days=1), parent_span_id="r", model_id="two"),
        _span("outside", "x", start_time=NOW - timedelta(hours=1)),
        _span("upper", "x", start_time=end),
        _span("foreign", "x", project_id=P + "-other"),
    ])

    async def load(metric, adv=()):
        return await investigations.groups(P, start, end, metric, list(adv))

    rows = await load("failures", ["quality"])
    latest = next(r for r in rows if r["dimension"] == "total" and r["recent"])
    assert (latest["n"], latest["amount"], latest["example"]) == (2, 1, "T1")
    prior = {r["dimension"]: r for r in rows if not r["recent"]}
    assert prior["total"]["n"] == 1 and prior["mixed"]["n"] == 1
    assert (prior["version"]["owner_id"], prior["version"]["item"]) == ("a", "v")
    assert not any(r["amount"] for r in await load("failures", ["tool_ok", "quality"]))
    for metric, expected in (("errors", 1), ("traces", 2), ("cost", .25), ("tokens", 15), ("p95", 1900)):
        current = next(r for r in await load(metric) if r["dimension"] == "total" and r["recent"])
        assert current["amount"] == expected


async def test_cost_efficiency_requires_full_price_and_decisive_grades(store, monkeypatch):
    from tracely.infrastructure import spans
    from tracely.infrastructure.spans import efficiency, writer
    from tracely.infrastructure.spans.score_writer import ScoreWriter

    monkeypatch.setattr(spans, "POSTGRES", True)
    project = "cost-efficiency"

    def call(tid, n=0, price=1, error=False, **kw):
        start = NOW + timedelta(seconds=n)
        return _span(tid, str(n), start_time=start, end_time=start + timedelta(seconds=2),
                     agent_id="a", type="GENERATION", model_id="model", project_id=project,
                     cost_details={"reported": price} if price is not None else {},
                     level="ERROR" if error else "DEFAULT", **kw)

    writer.insert_events([
        call("one", error=True, conversation_id="ok"),
        call("one", 3, 2, conversation_id="ok"),
        call("two", 6, conversation_id="ok"),
        call("failed"), call("unpriced", price=None), call("ungraded"),
        call("partial", conversation_id="missing"), call("no-grade", conversation_id="missing"),
        call("broken"), call("internal", internal_kind="eval"),
        call("parallel", error=True), call("parallel", 1),
        call("later", 8, conversation_id="thread"),
    ])
    scores = ScoreWriter()
    for tid, thread, results in [
        ("one", "ok", [_Res("goal", "PASS"), _Res("quality", "FAIL")]),
        ("two", "ok", [_Res("goal", "PASS")]),
        ("failed", "failed", [_Res("goal", "PASS"), _Res("thread", "FAIL", "CONVERSATION")]),
        ("unpriced", "", [_Res("goal", "PASS")]),
        ("partial", "missing", [_Res("goal", "PASS")]),
        ("broken", "", [_Res("goal", "PASS"), _Res("other", "ERROR")]),
        ("later", "thread", [_Res("thread", "PASS", "CONVERSATION")]),
    ]:
        scores.write_eval_scores(project, tid, "", results, thread)

    result = await efficiency.report(project, NOW, NOW + timedelta(minutes=1), ["quality"], {})
    assert (result["conversations"], result["eligible"], result["successes"]) == (8, 3, 2)
    assert result["per_success"] == 3
    assert (result["retry_calls"], result["retry_usd"]) == (1, 2)
    assert result["retries"][0]["retry_trace"] == "one"


async def test_custom_trend_bounds_include_only_traces_starting_within_range(store, monkeypatch):
    from tracely.infrastructure import spans
    from tracely.infrastructure.spans import reads, spending, writer

    monkeypatch.setattr(spans, "POSTGRES", True)
    start = NOW - timedelta(days=20)
    end = start + timedelta(days=2)
    writer.insert_events([
        _span(str(i), "root", model_id="m", project_id="range", start_time=ts,
              usage_details={"input": 20}, cost_details={"reported": .01})
        for i, ts in enumerate((start - timedelta(seconds=1), start, end, NOW))
    ])
    window = (start, end)
    assert (await reads.ops_metrics("range", 2, window=window))["summary"]["traces"] == 1
    assert (await reads.daily_trace_failures("range", 2, window=window))[0]["traces"] == 1
    assert await reads.trace_failure_totals("range", 2, window=window) == (1, 0)
    assert await reads.traces_in_window("range", 2, window=window) == 1
    assert await reads.evaluator_cost("range", 2, window=window) == []
    rows, _ = await spending.usage("range", start, NOW - timedelta(days=1),
                                   NOW + timedelta(seconds=1), until=end)
    assert sum(r["calls"] for r in rows if r["selected"]) == 1
    assert sum(r["calls"] for r in rows if r["monthly"]) == 1


async def test_combined_session_filters_keep_whole_threads_and_count(store):
    from tracely.domain.traces.filters import TraceFilters
    from tracely.infrastructure.spans import reads, writer

    _seed(store)
    writer.insert_events([_span("unpriced", "s", input="hello", model_id="m")])
    filters = TraceFilters(
        grade="FAIL", model="m", meta_key="customer", meta_value="acme",
        min_cost_usd=0.25, max_cost_usd=0.25, min_latency_ms=2000, max_latency_ms=2000,
    )
    page = await reads.sessions_overview(P, 1, 0, filters=filters, multi=True, q="thanks")
    assert [(r["thread"], r["grade"], r["turns"], r["cost"]) for r in page] == [
        ("C", "FAIL", 2, 0.25)
    ]
    assert await reads.sessions_overview(P, 1, 0, filters=filters, count_only=True) == 1
    for overrides in (dict(grade="PASS"), dict(model="missing"), dict(meta_value="Acme"),
                      dict(max_cost_usd=0.24, min_cost_usd=0), dict(min_latency_ms=2001, max_latency_ms=None)):
        mismatch = filters.model_copy(update=overrides)
        assert await reads.sessions_overview(P, 1, 0, filters=mismatch, count_only=True) == 0
    assert await reads.sessions_overview(P, 1, 0, filters=TraceFilters(max_cost_usd=0)) == []
    unknown = await reads.sessions_overview(P, 1, 0, filters=TraceFilters(grade="UNGRADED"))
    assert unknown[0]["thread"] == "unpriced"


@pytest.mark.asyncio
async def test_release_cohorts_exclude_other_traffic(store, monkeypatch):
    from tracely.infrastructure import spans
    from tracely.infrastructure.spans import releases, writer
    from tracely.infrastructure.spans.score_writer import ScoreWriter

    monkeypatch.setattr(spans, "POSTGRES", True)
    project = "release-project"
    events = []
    scores = ScoreWriter()
    for i, (minutes, version, env, verdict) in enumerate([
        (-61, "old", "prod", "FAIL"),  # before matched window
        (-20, "old", "prod", "PASS"),
        (0, "new", "prod", "FAIL"),
        (1, "new", "prod", "ERROR"),
        (2, "old", "prod", "PASS"),  # residual traffic
        (3, "newer", "dev", "FAIL"),
    ]):
        tid = f"release-{i}"
        events.append(_span(tid, tid, project_id=project, start_time=NOW+timedelta(minutes=minutes),
                            agent_id="agent", agent_version_id=version, env=env, model_id="model",
                            cost_details={"usd": 0.2} if i != 3 else {}))
        scores.write_eval_scores(project, tid, tid, [_Res("quality", verdict), _Res("opinion", "FAIL")], thread_id=tid)
    writer.insert_events(events)
    rows = await releases.cohorts(project, NOW-timedelta(hours=1), NOW+timedelta(hours=1), ["opinion"])
    assert len(rows) == 2
    samples = {r["version"]: r for r in rows}
    assert samples["old"]["traces"] == 1 and samples["old"]["failures"] == 0
    new = samples["new"]
    assert new["traces"] == 2 and new["evaluated"] == new["failures"] == 1
    assert new["priced_count"] == 1 and new["mean_cost"] == pytest.approx(0.2)
    assert new["example"] == "release-2"


async def test_conversation_grade_requires_coverage_and_ignores_advisory(store):
    from tracely.infrastructure.spans import reads, writer
    from tracely.infrastructure.spans.score_writer import ScoreWriter

    _seed(store)
    writer.insert_events([
        _span("u1", "a", input="first", conversation_id="U"),
        _span("u2", "b", input="second", conversation_id="U"),
    ])
    sw = ScoreWriter()

    async def grade():
        rows = await reads.sessions_overview(P, 10, 0, advisory=["style"])
        row = next(r for r in rows if r["thread"] == "U")
        assert row["turns"] == 2
        assert row["failing"] == int(row["grade"] == "FAIL")
        return row["grade"]

    sw.write_eval_scores(P, "u1", "u1", [_Res("tool", "PASS"), _Res("style", "FAIL")], thread_id="U")
    assert await grade() == "UNGRADED"  # second turn still uncovered
    sw.write_eval_scores(P, "u1", "u1", [_Res("whole", "PASS", "CONVERSATION")], thread_id="U")
    assert await grade() == "PASS"
    sw.write_eval_scores(P, "u2", "u2", [_Res("tool", "SKIP")], thread_id="U")
    assert await grade() == "UNGRADED"
    sw.write_eval_scores(P, "u2", "u2", [_Res("judge", "ERROR")], thread_id="U")
    assert await grade() == "ERROR"
    sw.write_eval_scores(P, "u2", "u2", [_Res("policy", "FAIL", "CONVERSATION")], thread_id="U")
    assert await grade() == "FAIL"


@pytest.mark.asyncio
async def test_readiness_requires_matching_staging_version(store, monkeypatch):
    from tracely.infrastructure import spans
    from tracely.infrastructure.spans import readiness, writer
    from tracely.infrastructure.spans.score_writer import ScoreWriter

    monkeypatch.setattr(spans, "POSTGRES", True)
    project = "release-check"
    rows = []
    for i, (env, ref) in enumerate([
        ("prod", "old"), ("staging", "abc"), ("staging", "abc"),
        ("staging", "old"), ("dev", "abc"), ("staging", ""),
    ]):
        tid = f"release-check-{i}"
        rows.append(_span(tid, tid, project_id=project, env=env, agent_id="shop",
                          metadata={"tracely.agent.version": ref}, model_id="m",
                          cost_details={} if i == 2 else {"reported": 0.01}))
        scores = [_Res("good", "PASS"), _Res("advisory", "FAIL")]
        if i == 1:
            scores.append(_Res("invalid", "SKIP"))
        ScoreWriter().write_eval_scores(project, tid, tid, scores, thread_id=tid)
    writer.insert_events(rows)
    args = (NOW + timedelta(minutes=5), ["advisory"])
    result = await readiness.environments(project, "shop", "abc", *args)
    assert result["prod"]["traces"] == 1
    stage = result["staging"]
    assert stage["traces"] == 2
    assert stage["graded"] == stage["priced"] == 1
    assert stage["failed"] == 0
    assert "staging" not in await readiness.environments(project, "shop", "other", *args)
