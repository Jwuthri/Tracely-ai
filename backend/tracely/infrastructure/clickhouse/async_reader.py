"""Async read access to ClickHouse for the API layer.

EVERY ClickHouse query the routers need lives here — routers parse the request, await these,
and shape the HTTP response; they never embed SQL. This is the async twin of
`trace_reader.TraceReader` (the sync reader used by Celery workers and the
regression/gate/failure-intel services). One place owns the column lists and parameter
shapes, so a schema change touches one file.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime

from tracely.domain.traces.filters import TraceFilters
from tracely.domain.traces.metadata import parse_thread_meta
from tracely.domain.traces.spans import system_prompt
from tracely.infrastructure.clickhouse.client import get_async_client
from tracely.infrastructure.clickhouse.trace_reader import _SPAN_COLS
from tracely.infrastructure.spans import session_filters

# Online-eval score filter: auto/on-demand evaluator results only (regression/gate verdict
# rows carry an evaluation_case_id and are excluded everywhere in the UI reads).
_ONLINE = "source = 'EVAL' AND evaluation_case_id = ''"

# A trace counts as failing iff it has a FAIL on a NON-advisory evaluator. "Advisory" evaluators
# (the subjective answer-quality judge, etc.) are excluded via the `{adv:Array(String)}` bind param —
# the SQL twin of `domain.evaluation.verdict`. Every consumer binds `adv` (the project's advisory
# score-names from `repositories.advisory_score_names`); an empty array excludes nothing
# (`x NOT IN []` is always true in ClickHouse). This replaced the hardcoded `name != 'tracely.run.quality'`
# magic string, which special-cased one judge and was applied inconsistently across the read paths.
_FAILING = (
    "SELECT trace_id FROM scores FINAL WHERE project_id = {p:String} "
    f"AND {_ONLINE} AND verdict = 'FAIL' "
    "AND name NOT IN {adv:Array(String)}"
)

_SCORE_COLS = (
    "name, evaluation_level, observation_id, value, string_value, verdict, comment, data_type, "
    "metadata['eval.revision'] AS evaluator_revision, metadata['eval.evaluator_id'] AS evaluator_id"
)

# Recordings of Tracely's own work (an evaluation, a scenario run — see `domain/introspection.py`)
# live in `events` like any trace, but they are ABOUT the product rather than produced by the
# customer's agent. Every list, count and metric excludes them, or a project's trace count would
# double the day evaluators were switched on. Two deliberate exceptions: fetch-by-id readers (so a
# recording opens like any trace) and `sessions_overview(include_internal=True)`, which is what the
# traces list's "Evals" toggle asks for.
_REAL = "internal_kind = ''"


# How far past a window's edges a trace's spans are read, in both directions. Exactness would mean
# reading every partition: before `from`, to prove a trace has no earlier span (i.e. did not start
# before the window); after `to`, to collect every later span of a trace that started inside it.
# This bound keeps every scan pruned by `start_time` to the window plus a day on each side. What
# it gives up, by construction:
# - a trace with a span more than this long before `from` and NO span in between is taken to start
#   at its first span after `from`: listed in this window too, with those spans only (so such a
#   trace can appear in two windows);
# - a trace that started before `to` and still emits spans more than this long after `to` shows
#   only its spans up to that point (it is cut at the bound).
# A trace that keeps emitting spans is classified correctly however long it runs — only a silent
# gap longer than the bound misleads the first case. Each conversation turn is its own trace, so a
# day inside one trace is rare. The Postgres store is exact (`traces.ts_min`, whole-trace rollup);
# the copy verifier sees the difference only for such traces.
#
# Cost: the subquery reads the window plus this slack, under FINAL. For a short window that is
# most of the read (a 1-hour traces-list range scans ~49 h). Monitors do not use it: they count a
# trace by its last activity over about two of their own windows (`MONITOR_SCAN_WINDOWS`).
TRACE_WINDOW_SLACK_HOURS = 24


def _window_prune(lo: str | None, hi: str | None) -> str:
    """The spans read for traces that started in `[lo, hi)`: none of them starts before `lo`
    (exact), and none is read past `hi` plus the slack (see `TRACE_WINDOW_SLACK_HOURS`)."""
    prune = f" AND start_time >= {lo}" if lo else ""
    if hi:
        prune += f" AND start_time < ({hi}) + toIntervalHour({TRACE_WINDOW_SLACK_HOURS})"
    return prune


def _started_in(lo: str | None, hi: str | None = None) -> str:
    """` AND …` keeping only the spans of traces whose FIRST span started in `[lo, hi)`.

    The one time-window rule, shared with the Postgres store (`ts_min`, design doc 14 §5): a
    trace belongs to the window it started in, and everything it shows is the whole trace. Read
    per span instead, a trace straddling `lo` was listed with only its later spans' turns, tokens
    and cost, and one crossing midnight was counted on two days.

    Every scan is pruned by `start_time` (partitions and the `toStartOfMinute(start_time)` sort
    key) to the window plus `TRACE_WINDOW_SLACK_HOURS` on each side — see that constant for what
    the bound gives up and costs. With no `lo`, nothing bounds the scan from below: everything
    before `hi` is a candidate, as it always was. The subquery's `start_time < hi` is exact: a
    trace whose first span is before `hi` has a span before `hi`."""
    assert lo or hi, "a window needs at least one bound"
    scan, having = "", []
    if lo:
        scan += f" AND start_time >= ({lo}) - toIntervalHour({TRACE_WINDOW_SLACK_HOURS})"
        having.append(f"min(start_time) >= {lo}")
    if hi:
        scan += f" AND start_time < {hi}"
        having.append(f"min(start_time) < {hi}")
    return (
        f"{_window_prune(lo, hi)} AND trace_id IN (SELECT trace_id FROM events FINAL WHERE project_id = {{p:String}} AND is_deleted = 0"
        f"{scan} GROUP BY trace_id HAVING {' AND '.join(having)})"
    )


# Monitors are the one exception to `_started_in` (design doc 14 §5, change 9): they count a trace by
# its LAST activity — `max(coalesce(end_time, start_time))`, the Postgres store's `traces.ts_max` —
# in the last W minutes. Counted by its start instead, a run longer than W minus its grading time was
# only ever sampled while still ungraded, so its FAIL never reached the alert.
#
# The scan reads spans that started in the last `MONITOR_SCAN_WINDOWS` x W minutes, so a check
# reads about two of its own windows of `events` (a 60-minute monitor reads 2 h of spans, not the
# ~25 h a trace-start look-back needed), and only those traces' scores. What the bound gives up: a trace whose only activity in the window
# is a span that started more than W before the window (a single span longer than W) is missed;
# with `target_agent`, a trace whose root span started before the scan is attributed from its
# later spans (`_TRACE_AGENT`'s fallbacks: the app-root span, then any span's agent). Postgres is
# exact (`ts_max`, `traces.agent_id`).
MONITOR_SCAN_WINDOWS = 2


def _active_in_last(window: str) -> tuple[str, str]:
    """`(span scan, trace condition)` for traces whose last activity is in the last `window`
    minutes: a `WHERE` prune on `start_time` and the `HAVING` that decides it."""
    return (
        f" AND start_time >= now() - toIntervalMinute({MONITOR_SCAN_WINDOWS} * {window})",
        f"max(coalesce(end_time, start_time)) >= now() - toIntervalMinute({window})",
    )


# A TRACE's agent — the SQL twin of `domain.traces.spans.root_span`, and what the traces list's
# conversation-level Agent column, the per-agent reads below and every agent-scoped feature key off.
# The `is_app_root` half is load-bearing, not tidiness: a run Tracely drove through `traceparent`
# (a scenario, `simulate`, any customer honouring the header) has NO parent-less span, so keying on
# `parent_span_id = ''` alone left those traces with a BLANK agent — invisible in the Agent column
# and skipped by every per-agent read, while Python's `root_span` happily found one. Same rule both
# sides or the two disagree about which agent a conversation belongs to.
# Assumes a GROUP BY over one trace's spans.
# Ordered, not OR'd: `is_app_root` is also set by a *marked* span (`tracely.is_app_root`,
# langfuse's `as_root`), which a framework can stamp on a child. OR-ing the two would leave
# `anyIf` free to pick that child's agent over the real root's — a trace filed under its
# sub-agent, non-deterministically.
_TRACE_AGENT = (
    "if(anyIf(agent_id, parent_span_id = '') != '', anyIf(agent_id, parent_span_id = ''), "
    "if(anyIf(agent_id, is_app_root) != '', anyIf(agent_id, is_app_root), "
    "anyIf(agent_id, agent_id != '')))"
)


# ── traces ────────────────────────────────────────────────────────────────────


async def traces_overview(project_id: str, limit: int, advisory: Sequence[str] = ()) -> list[dict]:
    """Newest traces with span counts + the per-trace online-eval verdict (advisory FAILs excluded)."""
    client = await get_async_client()
    res = await client.query(
        f"""
        SELECT trace_id,
               min(start_time)                       AS ts,
               count()                               AS spans,
               -- The parentless span names the trace, but there isn't always one: if the app's
               -- spans hang off a parent that was never exported to us (another instrumentation's
               -- server span, say), every span here has a parent and this went empty — which the
               -- dashboard then rendered as the literal word "trace" on every row. Fall back to
               -- the earliest span, which is the closest thing to a root we hold.
               if({_root("name")} != '', {_root("name")},
                  argMin(name, start_time))          AS root_name,
               {_TRACE_AGENT}                        AS agent_id,
               maxIf(1, level = 'ERROR')             AS has_error
        -- FINAL, like every other read: without it a span re-delivered by a retrying exporter is
        -- still two unmerged rows here, and `count()` reports a span total nothing else agrees with.
        FROM events FINAL
        WHERE project_id = {{p:String}} AND internal_kind = ''
        GROUP BY trace_id
        ORDER BY ts DESC
        LIMIT {{n:UInt32}}
        """,
        parameters={"p": project_id, "n": max(limit, 0)},
    )
    rows = [dict(zip(res.column_names, row)) for row in res.result_rows]
    ev = await client.query(
        "SELECT trace_id, maxIf(1, verdict = 'FAIL' AND name NOT IN {adv:Array(String)}) AS fail "
        f"FROM scores FINAL WHERE project_id = {{p:String}} AND {_ONLINE} AND verdict NOT IN ('ERROR', 'SKIP', 'NOT_RUN') "
        "GROUP BY trace_id",
        parameters={"p": project_id, "adv": list(advisory)},
    )
    verdict = {r[0]: ("FAIL" if r[1] else "PASS") for r in ev.result_rows}
    for r in rows:
        r["eval"] = verdict.get(r["trace_id"])
    return rows


async def latest_ingestion(project_id: str, agent_ids: list[str]) -> list[dict]:
    """Keep all fields from the same last written span, including on timestamp ties."""
    client = await get_async_client()
    result = await client.query(
        """
        SELECT agent_id, latest.1 AS trace_id, latest.2 AS created_at,
               latest.3 AS telemetry_sdk_language, latest.4 AS telemetry_sdk_name,
               latest.5 AS telemetry_sdk_version
        FROM (
            SELECT agent_id,
                   argMax(tuple(trace_id, created_at, telemetry_sdk_language,
                                telemetry_sdk_name, telemetry_sdk_version),
                          tuple(created_at, start_time, trace_id, span_id)) AS latest
            FROM events FINAL
            PREWHERE project_id = {p:String} AND internal_kind = ''
            WHERE is_deleted = 0 AND agent_id IN {agents:Array(String)}
              AND scope_name != 'tracely.simulation' AND is_sample = 0
              AND trace_id != ''
            GROUP BY agent_id
        )
        """,
        parameters={"p": project_id, "agents": agent_ids},
    )
    return [dict(zip(result.column_names, row)) for row in result.result_rows]


async def trace_spans(project_id: str, trace_id: str) -> list[dict]:
    """One trace's spans (ordered), as raw dicts with derived tokens/cost per span."""
    client = await get_async_client()
    res = await client.query(
        """
        SELECT span_id, parent_span_id, name, type, level, status_message,
               start_time, end_time, completion_start_time,
               agent_id, agent_run_id, turn_id, step_name,
               model_id, input, output, metadata, conversation_id,
               toUInt64(arraySum(mapValues(usage_details)))               AS tokens,
               toFloat64(arraySum(mapValues(cost_details)))               AS cost,
               notEmpty(cost_details) AS priced
        FROM events FINAL
        PREWHERE trace_id = {t:String}
        WHERE project_id = {p:String} AND is_deleted = 0
        ORDER BY start_time
        """,
        parameters={"p": project_id, "t": trace_id},
    )
    return [dict(zip(res.column_names, row)) for row in res.result_rows]


async def thread_spans_full(project_id: str, thread_id: str) -> list[dict]:
    """All spans across a thread with the SAME columns as the sync eval reader (`_SPAN_COLS`) — so
    the advanced-template PREVIEW resolves against data identical to what the run path grades. The
    `trace_spans` / sessions UI readers select a lighter, divergent set (no `tool_calls`, no
    `is_app_root`); do NOT reuse those here or the preview would lie about production."""
    client = await get_async_client()
    res = await client.query(
        f"SELECT {', '.join(_SPAN_COLS)} FROM events FINAL "
        "PREWHERE (conversation_id = {th:String} OR trace_id = {th:String}) "
        "WHERE project_id = {p:String} AND is_deleted = 0 "
        "ORDER BY start_time",
        parameters={"p": project_id, "th": thread_id},
    )
    return [dict(zip(res.column_names, row)) for row in res.result_rows]


async def thread_turn_count(project_id: str, thread_id: str) -> int:
    """How many turns (traces) a conversation holds — the denominator for chain progress.
    `_REAL` keeps Tracely's own eval/sim recordings out of the count, same as every listing."""
    client = await get_async_client()
    res = await client.query(
        "SELECT count(DISTINCT trace_id) FROM events FINAL "
        "WHERE project_id = {p:String} "
        "AND (conversation_id = {th:String} OR trace_id = {th:String}) "
        f"AND {_REAL}",
        parameters={"p": project_id, "th": thread_id},
    )
    return int(res.result_rows[0][0]) if res.result_rows else 0


async def trace_scores(project_id: str, trace_id: str, thread_id: str) -> list[dict]:
    """Online scores for one trace PLUS its thread's CONVERSATION-level scores (so the
    conversation metric columns render on the trace page)."""
    client = await get_async_client()
    res = await client.query(
        f"SELECT {_SCORE_COLS} "
        f"FROM scores FINAL WHERE project_id = {{p:String}} AND {_ONLINE} "
        "AND (trace_id = {t:String} OR (evaluation_level = 'CONVERSATION' AND session_id = {th:String})) "
        "ORDER BY evaluation_level, name",
        parameters={"p": project_id, "t": trace_id, "th": thread_id},
    )
    return [dict(zip(res.column_names, row)) for row in res.result_rows]


_Window = tuple[datetime, datetime] | None


def _period_params(window: _Window) -> dict:
    if not window:
        return {}
    return {"lo": int(window[0].timestamp() * 1000), "hi": int(window[1].timestamp() * 1000)}


def _period(window: _Window) -> str:
    if not window:
        return _started_in("subtractDays(now(), {d:UInt32})")
    return _started_in("fromUnixTimestamp64Milli({lo:Int64})", "fromUnixTimestamp64Milli({hi:Int64})")


async def evaluator_cost(project_id: str, days: int = 30, *, window: _Window = None) -> list[dict]:
    """LLM-judge token usage over the last `days` (from `scores.metadata`): one row per evaluator
    AND model, because each model has its own price and a column changes model (edited, or the
    context fallback). Oldest last use first, so an evaluator's last row is its latest model.
    Structural checks make no LLM call so they don't appear.
    Shape: `[{name, model, runs, input_tokens, output_tokens, total_tokens}]`."""
    client = await get_async_client()
    scored = (
        "created_at >= fromUnixTimestamp64Milli({lo:Int64}) AND created_at < fromUnixTimestamp64Milli({hi:Int64})"
        if window else "created_at >= now() - toIntervalDay({d:UInt32})"
    )
    res = await client.query(
        "SELECT name, metadata['eval.model'] AS model, "
        "countIf(mapContains(metadata, 'eval.total_tokens')) AS runs, "
        "sum(toUInt64OrZero(metadata['eval.input_tokens'])) AS input_tokens, "
        "sum(toUInt64OrZero(metadata['eval.output_tokens'])) AS output_tokens, "
        "sum(toUInt64OrZero(metadata['eval.total_tokens'])) AS total_tokens "
        f"FROM scores FINAL WHERE project_id = {{p:String}} AND {_ONLINE} "
        f"AND {scored} "
        "GROUP BY name, model HAVING runs > 0 ORDER BY max(created_at), model",
        parameters={"p": project_id, "d": days, **_period_params(window)},
    )
    return [dict(zip(res.column_names, row)) for row in res.result_rows]


async def traces_in_window(project_id: str, days: int, *, window: _Window = None) -> int:
    """Distinct production trace count over the last `days` — the denominator for $/1k-traces
    math on the cost view (so judge spend is normalized to traffic, not just an absolute total
    that grows with the demo seed). Production-only: env='ci' replay traces don't dilute the
    customer-facing rate."""
    client = await get_async_client()
    res = await client.query(
        "SELECT countDistinct(trace_id) FROM events FINAL "
        "WHERE project_id = {p:String}"
        + (_period(window) if window else _started_in("now() - toIntervalDay({d:UInt32})"))
        + f" AND env != 'ci' AND {_REAL}",
        parameters={"p": project_id, "d": days, **_period_params(window)},
    )
    rows = res.result_rows
    return int(rows[0][0]) if rows else 0


# ── monitors: score & trace samples over a time window ───────────────────────


async def score_samples_in_window(
    project_id: str,
    score_name: str,
    window_minutes: int,
    target_agent: str = "",
) -> list[dict]:
    """Samples (`{verdict, value}` dicts) for one evaluator over the last `window_minutes`,
    optionally scoped to `target_agent` (matched on `agent_id`). Used by the monitoring engine —
    `domain.monitoring.conditions.evaluate_condition` consumes these.

    Trace-scoped scores carry an `agent_run_id` we can match against — conversation scores don't
    (they're keyed by thread). When `target_agent` is set and the score is conversation-level the
    join would be ambiguous, so we restrict to trace-scoped rows. Empty `target_agent` matches
    everything across the project.

    The score is windowed by `created_at` (when it was graded, which is after the trace's last
    activity). The agent filter only attributes the score: a trace with a span of that agent,
    looked up over the same bounded scan as `trace_failure_samples_in_window`
    (`MONITOR_SCAN_WINDOWS` x W). It asks nothing about WHEN the agent was active — a sub-agent
    that finished minutes before the trace was graded still owns the score. What the bound gives
    up: a trace whose spans of that agent all started more than 2 x W ago."""
    client = await get_async_client()
    if target_agent:
        agent_scan, _ = _active_in_last("{w:UInt32}")
        # Join scores → events to filter by agent_id. Cheap because both are partitioned by month
        # and the window is short; we only pull rows in `target_agent`'s production traces.
        sql = (
            "SELECT s.verdict AS verdict, s.value AS value "
            "FROM scores AS s FINAL "
            "INNER JOIN ("
            "  SELECT trace_id FROM events FINAL WHERE project_id = {p:String} "
            f"  AND agent_id = {{ag:String}} AND env != 'ci' AND {_REAL}{agent_scan}"
            "  GROUP BY trace_id"
            ") AS e USING trace_id "
            f"WHERE s.project_id = {{p:String}} AND s.{_ONLINE} "
            "AND s.name = {n:String} "
            "AND s.created_at >= now() - toIntervalMinute({w:UInt32})"
        )
        params = {"p": project_id, "n": score_name, "w": window_minutes, "ag": target_agent}
    else:
        sql = (
            "SELECT verdict, value FROM scores FINAL "
            f"WHERE project_id = {{p:String}} AND {_ONLINE} "
            "AND name = {n:String} "
            "AND created_at >= now() - toIntervalMinute({w:UInt32})"
        )
        params = {"p": project_id, "n": score_name, "w": window_minutes}
    res = await client.query(sql, parameters=params)
    return [{"verdict": r[0] or "", "value": r[1]} for r in res.result_rows]


async def trace_failure_samples_in_window(
    project_id: str,
    window_minutes: int,
    advisory: Sequence[str],
    target_agent: str = "",
) -> list[dict]:
    """One sample per production trace whose LAST activity is in the window (`{verdict:
    'FAIL'|'PASS'}`; see `MONITOR_SCAN_WINDOWS`), using the same advisory-aware failing-trace
    definition as the trends page. Used by `trace_failure_rate` monitors only.

    Trace-scoped reads only: we collect each trace's `(agent_id, has_failing_non_advisory_score)`
    over its spans + scores. Empty `target_agent` matches everything."""
    client = await get_async_client()
    scan, active = _active_in_last("{w:UInt32}")
    sql = (
        "WITH trace_meta AS ( "
        f"  SELECT trace_id, {_TRACE_AGENT} AS root_agent "
        "  FROM events FINAL "
        # `_REAL` is load-bearing here, not tidiness. Tracely records its own evaluations as
        # traces, at `env='prod'`, roughly ONE PER GRADED TRACE. Without this they land in the
        # denominator carrying no scores — so they all read PASS, the sample count doubles and the
        # measured failure rate halves. A monitor set to fire at 20% would need 40% real failures.
        f"  WHERE project_id = {{p:String}} AND env != 'ci' AND {_REAL}{scan}"
        f"  GROUP BY trace_id HAVING {active}"
        "), trace_verdict AS ( "
        "  SELECT trace_id, maxIf(1, verdict = 'FAIL' AND name NOT IN {adv:Array(String)}) AS fail "
        f"  FROM scores FINAL WHERE project_id = {{p:String}} AND {_ONLINE} "
        # Only the sampled traces' scores: unbounded, this read every online score the project
        # kept (90 days) on every beat.
        "  AND trace_id IN (SELECT trace_id FROM trace_meta) "
        "  GROUP BY trace_id"
        ") "
        "SELECT IF(coalesce(v.fail, 0) = 1, 'FAIL', 'PASS') AS verdict "
        "FROM trace_meta AS m LEFT JOIN trace_verdict AS v USING trace_id "
        + ("WHERE m.root_agent = {ag:String}" if target_agent else "")
    )
    params: dict[str, object] = {
        "p": project_id,
        "w": window_minutes,
        "adv": list(advisory),
    }
    if target_agent:
        params["ag"] = target_agent
    res = await client.query(sql, parameters=params)
    return [{"verdict": r[0]} for r in res.result_rows]


# A score is only reviewable while the run behind it is still readable. Calibration asks a human to
# second-guess a verdict, and the evidence panel needs the spans to show what was judged — a score
# whose trace was deleted by hand or aged out by the events TTL renders as an empty card with
# nothing to grade. Nothing cascades scores when a trace goes (separate tables, no FK), so they pile
# up: 40% of one workspace's queue was unreviewable. `internal_kind = ''` keeps Tracely's own eval /
# sim runs out for the same reason every other listing does.
#
# ponytail: a subquery per call, not a join or a materialized flag. `events` is already the smaller
# side after the project filter; revisit if the queue ever feels slow. FINAL is not strictly needed
# for an existence test (an unmerged duplicate span is still the same trace present), but the read
# rule holds without exceptions here — see `tests/test_ch_read_invariants.py`.
_REVIEWABLE = (
    "trace_id IN (SELECT trace_id FROM events FINAL "
    "WHERE project_id = {p:String} AND internal_kind = '')"
)


async def evaluator_catalog(project_id: str) -> list[dict]:
    """Every evaluator that has produced a verdict-bearing online score, with its volume + fail count
    — the set of judges a reviewer can calibrate (independent of whether any have been labeled yet)."""
    client = await get_async_client()
    res = await client.query(
        "SELECT name, anyLast(evaluation_level) AS level, count() AS total, "
        "countIf(verdict = 'FAIL') AS fails "
        f"FROM scores FINAL WHERE project_id = {{p:String}} AND {_ONLINE} "
        "AND verdict NOT IN ('', 'ERROR', 'SKIP', 'NOT_RUN') "
        # Same filters as the queue below, or the header lies: "1 / 50" measured against rows the
        # reviewer will never be shown is a denominator nobody can ever finish.
        f"AND is_deleted = 0 AND {_REVIEWABLE} "
        "GROUP BY name ORDER BY total DESC",
        parameters={"p": project_id},
    )
    return [
        {"name": r[0], "level": r[1] or "", "total": int(r[2]), "fails": int(r[3])}
        for r in res.result_rows
    ]


async def evaluator_score_queue(
    project_id: str, name: str, limit: int = 25, offset: int = 0, verdict: str = ""
) -> list[dict]:
    """One page of verdict-bearing online scores for one evaluator — the labeling queue. Each row
    is a judge decision (its target identity + verdict + rationale comment) a reviewer labels.
    Optionally narrowed to one verdict (`FAIL` — the ones that block a merge).

    Only scores whose trace still exists are served (`_REVIEWABLE`): the reviewer is being asked to
    judge a verdict against its evidence, and a deleted or TTL-expired trace has none.

    Ordered by a hash of the score id, i.e. a *random sample*, not newest-first. Two reasons: an
    agreement % is only an estimate of the judge's accuracy if the labeled rows are a random draw,
    and newest-first serves the reviewer a screen of consecutive runs from the same batch — twenty
    near-identical PASSes teach nobody anything. The hash is deterministic, so the sample is stable
    across pages (a random ORDER BY would repeat some rows on page 2 and drop others)."""
    client = await get_async_client()
    res = await client.query(
        "SELECT trace_id, observation_id, session_id, evaluation_level, verdict, value, comment, "
        "toString(created_at) AS created_at "
        f"FROM scores FINAL WHERE project_id = {{p:String}} AND {_ONLINE} "
        "AND name = {n:String} AND verdict NOT IN ('', 'ERROR', 'SKIP', 'NOT_RUN') "
        # `is_deleted` matters even under FINAL: it collapses versions of a row, it does not drop
        # tombstoned ones — without this a deleted score is still served for review.
        f"AND is_deleted = 0 AND {_REVIEWABLE} "
        "AND ({v:String} = '' OR verdict = {v:String}) "
        "ORDER BY cityHash64(id) LIMIT {lim:UInt32} OFFSET {off:UInt32}",
        parameters={
            "p": project_id, "n": name, "lim": max(limit, 0), "off": max(offset, 0),
            "v": verdict.upper(),
        },
    )
    return [
        {
            "trace_id": r[0] or "",
            "observation_id": r[1] or "",
            "session_id": r[2] or "",
            "evaluation_level": r[3] or "",
            "verdict": r[4] or "",
            "value": r[5],
            "comment": r[6] or "",
            "created_at": r[7],
        }
        for r in res.result_rows
    ]


# ── sessions / threads ────────────────────────────────────────────────────────

# Sortable list columns → the aggregate each one displays. A whitelist, not a free-form column:
# ORDER BY cannot be parameterized, so anything else here would be string-interpolated SQL.
# Keys are the UI's sort ids; every expression is an alias from the outer SELECT below.
SESSION_SORTS = {
    "recent": "last_ts",  # default — last activity, what the list has always shown
    "started": "first_ts",  # the Datetime column renders first_ts, so its header sorts on that
    "duration": "dateDiff('millisecond', first_ts, last_ts)",
    "tokens": "tokens",
}


# What the traces list's text filter searches, server-side: any span's input or output in the
# thread (`text_hit`, computed per span so no message text is held in memory), plus the model id,
# user metadata (keys and values, as the JSON string), agent id and — for an internal run — its
# title and subject. Case-insensitive substring; no tokenising. Defined once so the count and the
# page agree.
_SESSION_HAYSTACK = "concat(model, ' ', metadata, ' ', agent_id, ' ', _root_name, ' ', subject_id)"


def session_filter_clauses(failing: bool | None, multi: bool | None, q: str) -> tuple[str, dict]:
    """The status / multi-turn / text filters as HAVING fragments over the thread rollup — the
    whole dataset, not the loaded page. Returns `(sql_suffix, params)`; `None` = don't filter."""
    parts, params = [], {}
    if failing is True:
        parts.append(" AND failing = 1")
    elif failing is False:
        parts.append(" AND failing = 0")
    if multi is True:
        parts.append(" AND turns > 1")
    elif multi is False:
        parts.append(" AND turns = 1")
    if q and q.strip():
        parts.append(
            f" AND (text_hit = 1 OR positionCaseInsensitiveUTF8({_SESSION_HAYSTACK}, {{q:String}}) > 0)"
        )
        params["q"] = q.strip()[:200]
    return "".join(parts), params


def session_order_clause(sort: str, order: str) -> str:
    """ORDER BY for the threads list. Unknown keys fall back to the default rather than raising:
    a sort is a view preference, and 400-ing a stale link is worse than showing the usual order.

    The tie-breaks are load-bearing, not cosmetic. Ties are the common case here (duration 0,
    tokens 0), and LIMIT/OFFSET over a non-deterministic order silently repeats some threads on
    page 2 while dropping others entirely.

    `thread` is the one that makes the order TOTAL, and it is why this ends in a unique column
    rather than `last_ts`: under the default `recent` sort the expression IS `last_ts`, so
    "… last_ts DESC, last_ts DESC" tie-broke nothing and paging quietly lost conversations — which
    a whole-workspace export makes obvious and the UI's "Load more" does not."""
    expr = SESSION_SORTS.get(sort, SESSION_SORTS["recent"])
    direction = "ASC" if str(order).lower() == "asc" else "DESC"
    return f"ORDER BY {expr} {direction}, last_ts DESC, thread ASC"


# A trace's display text: its ROOT span's input and output — the same two values every judge
# grades (`domain/evaluation/text.user_message` / `agent_answer`), so what the table shows is what
# was graded. No other span is consulted. Assumes a GROUP BY over one trace's spans.
#
# "Root" is `root_span`'s rule, ordered like `_TRACE_AGENT`: the parentless span, else the
# `is_app_root` one. The second half is most of production — an app whose spans hang off a server
# span it never exports has no parentless span at all, and keying on `parent_span_id = ''` alone
# showed every such conversation as "—" while the judges (Python `root_span`) graded it fine.
def _root(col: str) -> str:
    return (
        f"if(countIf(parent_span_id = '') > 0, anyIf({col}, parent_span_id = ''), "
        f"anyIf({col}, is_app_root))"
    )


def _root_has(col: str) -> str:
    """Whether the root span's `col` is non-empty, from the stored 1-byte `has_<col>` flag (DDL
    0006) — never the text itself, which for `input` is whole prompts: testing `input != ''`
    decompressed the entire column on every traces-list load."""
    flag = f"has_{col}"
    return (
        f"if(countIf(parent_span_id = '') > 0, max({flag} AND parent_span_id = ''), "
        f"max({flag} AND is_app_root))"
    )


_TRACE_INPUT = _root("input")
_TRACE_OUTPUT = _root("output")
# Whether `_TRACE_INPUT` / `_TRACE_OUTPUT` would be non-empty — without holding the text.
_TRACE_HAS_INPUT = _root_has("input")
_TRACE_HAS_OUTPUT = _root_has("output")


async def sessions_overview(
    project_id: str,
    limit: int,
    offset: int,
    from_ts: str | None = None,
    to_ts: str | None = None,
    advisory: Sequence[str] = (),
    include_internal: bool = False,
    sort: str = "recent",
    order: str = "desc",
    agent_id: str = "",
    failing: bool | None = None,
    multi: bool | None = None,
    q: str = "",
    count_only: bool = False,
    filters: TraceFilters | None = None,
) -> list[dict] | int:
    """Traces grouped into threads by conversation (a trace with no conversation is its own
    1-turn thread), newest-last-activity first, with per-thread rollups + parsed metadata.

    `failing` / `multi` / `q` filter the WHOLE thread set server-side (`session_filter_clauses`),
    so a match past the loaded page is still returned. `count_only=True` returns the number of
    threads matching the same filters — the page and its count are one query body.

    Each row carries `agent_id`: the registry agent of the thread's latest trace (its ROOT span's,
    the same attribution failure intel, regression and the gate use). `agent_id` as a filter keeps
    only threads whose traces belong to that agent — the traces list's Agent select.

    `include_internal` adds Tracely's own runs — an evaluation, a scenario — as ordinary rows,
    tagged with `internal_kind` so the table can mark them. Off by default: they are about the
    product, not the customer's agent, and unasked-for they double a project's trace list.
    The optional time window keeps the traces whose first span started in it, whole
    (`_started_in`); its lower bound also prunes the `toYYYYMM(start_time)` partitions. `advisory` excludes those
    evaluators' FAILs from the per-thread `failing` flag (see `_FAILING`). Content-less 1-turn
    threads (no input, no output, not failing) are dropped entirely — see the HAVING clause.

    `sort`/`order` reorder the whole list, not the page: the table's sortable headers have to see
    past the loaded window, or "sort by slowest" would only ever surface the slowest of the 50 rows
    already on screen.

    The message text is fetched LAST, for the page only. Rolling `input`/`output` strings up for
    every trace in the project held ~1 GiB per query at ~100k traces — the page and its count run
    together, so two of them plus the worker tipped ClickHouse over its memory limit and the traces
    tab 500'd. The rollup now carries only booleans and the two trace ids whose text the row shows;
    a second query reads the text for those ≤2×`limit` traces."""
    client = await get_async_client()
    order_clause = session_order_clause(sort, order)
    time_clause = ""
    internal_clause = "" if include_internal else f" AND {_REAL}"
    # PREWHERE, so an eval recording's judge prompt — which embeds the whole conversation, making
    # these the widest rows in the table, ~75% of them in prod — is never decompressed just to be
    # dropped. Safe under FINAL only because `internal_kind` is identical across every version of
    # a row (a tombstone copies it); `is_deleted` is NOT, which is why it stays in WHERE.
    internal_prewhere = "" if include_internal else f"PREWHERE {_REAL} "
    params: dict = {"p": project_id, "n": max(limit, 0), "o": max(offset, 0), "adv": list(advisory)}
    # A trace is in the window when its first span is (`_started_in`); its row is the whole trace.
    # The page's text query reuses only the prune: it reads whole traces it already picked.
    span_prune = ""
    if from_ts:
        params["from"] = from_ts
    if to_ts:
        params["to"] = to_ts
    if from_ts or to_ts:
        lo = "parseDateTimeBestEffort({from:String})" if from_ts else None
        hi = "parseDateTimeBestEffort({to:String})" if to_ts else None
        time_clause = _started_in(lo, hi)
        span_prune = _window_prune(lo, hi)
    agent_clause = ""
    if agent_id:
        agent_clause = "HAVING t_agent = {ag:String}"
        params["ag"] = agent_id
    filter_clause, fparams = session_filter_clauses(failing, multi, q)
    params.update(fparams)
    extra_turn, extra_thread, extra_where = session_filters.refine(filters, params, pg=False)
    filter_clause += extra_where
    # The text filter's per-span half — a flag, so no message is kept in the aggregation state.
    q_inner = q_outer = ""
    if "q" in fparams:
        q_inner = (
            ",\n            max(positionCaseInsensitiveUTF8(input, {q:String}) > 0"
            " OR positionCaseInsensitiveUTF8(output, {q:String}) > 0)  AS t_q"
        )
        q_outer = ",\n          max(t_q)                              AS text_hit"
    body = f"""
        SELECT
          if(conv != '', conv, trace_id)        AS thread,
          count()                               AS turns,
          argMax(t_agent, ts_max)               AS agent_id,
          -- An internal run is titled by its root span ("eval · 5 evaluator(s)"), not by the
          -- first GENERATION input — which for a recording is the judge's raw system prompt and
          -- reads as noise in the list. Its "answer" is what it was about. The text itself is
          -- filled in afterwards, from these two traces (see the docstring).
          argMin(trace_id, ts_min)              AS _first_trace,
          argMax(trace_id, ts_min)              AS _last_trace,
          max(t_root_name)                      AS _root_name,
          if(max(t_internal) != '', max(t_root_name) != '' OR max(t_subject) != '',
             max(t_has_input) OR max(t_has_output))  AS _has_content,
          sum(t_tokens)                         AS tokens,
          sum(t_input_tokens)                   AS input_tokens,
          sum(t_output_tokens)                  AS output_tokens,
          sum(t_cache_read)                     AS cache_read_tokens,
          sum(t_cache_write)                    AS cache_write_tokens,
          argMax(t_model, t_tokens)             AS model,
          sum(t_cost)                           AS cost,
          min(ts_min)                           AS first_ts,
          max(ts_max)                           AS last_ts,
          argMax(trace_id, ts_max)              AS last_trace_id,
          max(dateDiff('millisecond', ts_min, ts_max)) AS max_latency,
          {session_filters.GRADE} AS grade,
          toUInt8(grade = 'FAIL') AS failing,
          max(t_internal)                       AS internal_kind,
          max(t_subject)                        AS subject_id,
          toJSONString(CAST(
            (groupArrayArray(mapKeys(t_meta)), groupArrayArray(mapValues(t_meta))),
            'Map(String, String)'))             AS metadata{q_outer}{extra_thread}
        FROM (
          SELECT trace_id,
            max(conversation_id)                                          AS conv,
            {_TRACE_HAS_INPUT}                                            AS t_has_input,
            {_TRACE_HAS_OUTPUT} AS t_has_output,
            toUInt64(sum(arraySum(mapValues(usage_details))))             AS t_tokens,
            toUInt64(sum(usage_details['input']))                         AS t_input_tokens,
            toUInt64(sum(usage_details['output']))                        AS t_output_tokens,
            toUInt64(sum(toUInt64OrZero(metadata['tracely.usage.cache_read_tokens']))) AS t_cache_read,
            toUInt64(sum(toUInt64OrZero(metadata['tracely.usage.cache_write_tokens']))) AS t_cache_write,
            argMaxIf(model_id, arraySum(mapValues(usage_details)),
                     type = 'GENERATION' AND model_id != '')              AS t_model,
            toFloat64(sum(arraySum(mapValues(cost_details))))             AS t_cost,
            min(start_time)                                               AS ts_min,
            max(coalesce(end_time, start_time))                           AS ts_max,
            max(internal_kind)                                            AS t_internal,
            max(subject_id)                                               AS t_subject,
            {_root("name")}                                               AS t_root_name,
            {_TRACE_AGENT}                                                AS t_agent,
            CAST(
              (groupArrayArray(mapKeys(mapFilter((k, v) -> startsWith(k, 'tracely.metadata.'), CAST(metadata, 'Map(String, String)')))),
               groupArrayArray(mapValues(mapFilter((k, v) -> startsWith(k, 'tracely.metadata.'), CAST(metadata, 'Map(String, String)'))))),
              'Map(String, String)')                                      AS t_meta{q_inner}{extra_turn}
          FROM events FINAL {internal_prewhere}WHERE project_id = {{p:String}} AND is_deleted = 0{time_clause}
          GROUP BY trace_id
          {agent_clause}
        ) AS t
        LEFT JOIN (
            SELECT trace_id, {session_filters.RANK} AS turn_rank
            FROM scores FINAL WHERE project_id={{p:String}} AND is_deleted=0 AND {_ONLINE}
              AND verdict IN ('PASS','FAIL','ERROR','SKIP')
              AND name NOT IN {{adv:Array(String)}} AND evaluation_level!='CONVERSATION'
            GROUP BY trace_id
        ) AS ts USING (trace_id)
        LEFT JOIN (
            SELECT session_id, {session_filters.RANK} AS thread_rank
            FROM scores FINAL WHERE project_id={{p:String}} AND is_deleted=0 AND {_ONLINE}
              AND verdict IN ('PASS','FAIL','ERROR','SKIP')
              AND name NOT IN {{adv:Array(String)}} AND evaluation_level='CONVERSATION'
            GROUP BY session_id
        ) AS cs ON cs.session_id = if(t.conv != '', t.conv, t.trace_id)
        GROUP BY thread
        -- Drop 1-turn threads with no message content on either side (e.g. a lone TOOL/RETRIEVER
        -- span the output-normalizer couldn't map to text) unless an evaluator flagged it — pure
        -- ingestion noise, not a conversation worth listing.
        HAVING NOT (turns = 1 AND NOT _has_content AND failing = 0){filter_clause}
        """
    if count_only:
        res = await client.query(f"SELECT count() FROM ({body})", parameters=params)
        return int(res.result_rows[0][0]) if res.result_rows else 0
    res = await client.query(
        f"{body}\n        {order_clause}\n        LIMIT {{n:UInt32}} OFFSET {{o:UInt32}}",
        parameters=params,
    )
    rows = [dict(zip(res.column_names, row)) for row in res.result_rows]
    texts = await _trace_texts(
        client,
        project_id,
        {t for r in rows if not r["internal_kind"] for t in (r["_first_trace"], r["_last_trace"])},
        span_prune + internal_clause,
        params,
    )
    for d in rows:
        first, last = d.pop("_first_trace"), d.pop("_last_trace")
        root_name = d.pop("_root_name")
        d.pop("_has_content")
        d.pop("text_hit", None)
        session_filters.clean(d)
        if d["internal_kind"]:
            d["first_input"], d["last_output"] = root_name, d["subject_id"]
        else:
            d["first_input"] = texts.get(first, ("", ""))[0]
            d["last_output"] = texts.get(last, ("", ""))[1]
        d["metadata"] = parse_thread_meta(d.get("metadata"))
    return rows


async def _trace_texts(
    client, project_id: str, trace_ids: set[str], span_clause: str, params: dict
) -> dict[str, tuple[str, str]]:
    """`trace_id -> (input, output)` display text for a page's traces — the second half of
    `sessions_overview`. `span_clause` is that query's span prune (`_window_prune`) plus its
    internal filter: the page's traces are already picked, so this reads the same spans of them
    that their rows were rolled up from."""
    if not trace_ids:
        return {}
    res = await client.query(
        f"""
        SELECT trace_id, {_TRACE_INPUT} AS t_input, {_TRACE_OUTPUT} AS t_output
        FROM events FINAL
        PREWHERE trace_id IN {{ids:Array(String)}}
        WHERE project_id = {{p:String}} AND is_deleted = 0{span_clause}
        GROUP BY trace_id
        """,
        parameters={
            **{k: v for k, v in params.items() if k in ("from", "to")},
            "p": project_id,
            "ids": sorted(trace_ids),
        },
    )
    return {r[0]: (r[1], r[2]) for r in res.result_rows}


async def thread_agents(
    project_id: str, thread_id: str, spans: list[dict] | None = None
) -> list[dict]:
    """The agents that participated in a thread and the tools each used, DERIVED from the thread's
    spans (Tracely ingests OTLP — there is no richer agent catalog than the trace itself). Each:
    `{agent_id, tools: [{name, count}], span_count, tool_call_count, system_prompt, models}` where
    `count` is the number of executed TOOL spans for that tool (a tool only *requested* — seen in
    `tool_call_names` — shows count 0). `system_prompt` is recovered from the agent's own messages
    and is "" when its traces never sent one; `models` are the distinct `model_id`s it ran on.
    Sorted by tool activity then span volume. The router resolves friendly names. `spans` are the
    thread's `thread_spans_full`, for a caller that already read them."""
    if spans is None:
        spans = await thread_spans_full(project_id, thread_id)
    spans_by_agent: dict[str, int] = defaultdict(int)
    tools_touched: dict[str, set[str]] = defaultdict(set)
    tool_execs: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    by_agent: dict[str, list[dict]] = defaultdict(list)
    models: dict[str, set[str]] = defaultdict(set)
    for s in spans:
        aid = s.get("agent_id") or ""
        spans_by_agent[aid] += 1
        by_agent[aid].append(s)
        if s.get("model_id"):
            models[aid].add(str(s["model_id"]))
        name = s.get("name")
        if s.get("type") == "TOOL" and name:
            tool_execs[aid][str(name)] += 1
            tools_touched[aid].add(str(name))
        for t in s.get("tool_call_names") or []:
            if t:
                tools_touched[aid].add(str(t))

    out: list[dict] = []
    for aid, span_count in spans_by_agent.items():
        tools = sorted(
            ({"name": n, "count": tool_execs[aid].get(n, 0)} for n in tools_touched[aid]),
            key=lambda t: (-t["count"], t["name"]),
        )
        out.append(
            {
                "agent_id": aid,
                "tools": tools,
                "span_count": span_count,
                "tool_call_count": sum(t["count"] for t in tools),
                "system_prompt": system_prompt(by_agent[aid]),
                "models": sorted(models[aid]),
            }
        )
    out.sort(key=lambda a: (a["tool_call_count"], a["span_count"]), reverse=True)
    return out


async def session_turns(
    project_id: str, thread_id: str, advisory: Sequence[str] = ()
) -> list[dict]:
    """The turns (traces) inside one thread, oldest-first — a simple conversation replay. `advisory`
    excludes those evaluators' FAILs from each turn's `failing` flag (see `_FAILING`)."""
    client = await get_async_client()
    res = await client.query(
        f"""
        SELECT trace_id,
               -- An internal run's "message" is what it did, not the judge's raw prompt: the root
               -- span already says `eval · msg · 5 column(s)` and carries the verdict summary.
               -- Same reason the list title is derived this way (see `sessions_overview`).
               -- The inner aliases are t_* so these names don't resolve back into the aggregates.
               -- An AUDIT thread is the exception: it is a real conversation (attacker ⇄ target),
               -- so its turns read as messages like any other thread's.
               if(internal NOT IN ('', 'audit'), root_in, t_input)   AS input,
               if(internal NOT IN ('', 'audit'), root_out, t_output) AS output,
               tokens, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
               model, cost, latency_ms, ts, failing
        FROM (
          SELECT trace_id,
            max(conversation_id)                                          AS conv,
            max(internal_kind)                                            AS internal,
            concat({_root("name")}, '\n\n', coalesce({_TRACE_INPUT}, '')) AS root_in,
            coalesce({_TRACE_OUTPUT}, '')                                 AS root_out,
            -- the ROOT span's input/output: exactly what every judge grades (see _TRACE_INPUT)
            {_TRACE_INPUT}                                                AS t_input,
            {_TRACE_OUTPUT}                                               AS t_output,
            toUInt64(sum(arraySum(mapValues(usage_details))))             AS tokens,
            toUInt64(sum(usage_details['input']))                         AS input_tokens,
            toUInt64(sum(usage_details['output']))                        AS output_tokens,
            toUInt64(sum(toUInt64OrZero(metadata['tracely.usage.cache_read_tokens']))) AS cache_read_tokens,
            toUInt64(sum(toUInt64OrZero(metadata['tracely.usage.cache_write_tokens']))) AS cache_write_tokens,
            argMaxIf(model_id, arraySum(mapValues(usage_details)),
                     type = 'GENERATION' AND model_id != '')              AS model,
            toFloat64(sum(arraySum(mapValues(cost_details))))             AS cost,
            dateDiff('millisecond', min(start_time), max(coalesce(end_time, start_time))) AS latency_ms,
            min(start_time)                                               AS ts,
            maxIf(1, trace_id IN ({_FAILING}))                            AS failing
          -- Narrow to the thread INSIDE the subquery. The outer WHERE alone made opening one
          -- conversation group every span in the project first and throw all but one thread away:
          -- O(project) per page view. A thread's traces either carry its conversation_id or ARE it
          -- (a trace with no conversation is its own 1-turn thread) — same predicate the sync
          -- reader's `read_thread_spans` uses, and the bloom filter on conversation_id covers it.
          FROM events FINAL WHERE project_id = {{p:String}} AND is_deleted = 0
            AND (conversation_id = {{th:String}} OR trace_id = {{th:String}})
          GROUP BY trace_id
        )
        -- Still guarded: a trace whose id happens to equal this thread's while ALSO carrying a
        -- different conversation_id belongs to that other thread, not this one.
        WHERE if(conv != '', conv, trace_id) = {{th:String}}
        ORDER BY ts ASC
        """,
        parameters={"p": project_id, "th": thread_id, "adv": list(advisory)},
    )
    return [dict(zip(res.column_names, row)) for row in res.result_rows]


# ── scores ────────────────────────────────────────────────────────────────────


async def scores_by_trace(project_id: str, trace_ids: list[str]) -> dict[str, list[dict]]:
    """`{trace_id: [score, …]}` for the given traces (all levels, online evals only)."""
    if not trace_ids:
        return {}
    client = await get_async_client()
    res = await client.query(
        f"SELECT trace_id, {_SCORE_COLS} "
        f"FROM scores FINAL WHERE project_id = {{p:String}} AND trace_id IN {{t:Array(String)}} "
        f"AND {_ONLINE} ORDER BY evaluation_level, name",
        parameters={"p": project_id, "t": trace_ids},
    )
    by_trace: dict[str, list[dict]] = defaultdict(list)
    for row in res.result_rows:
        d = dict(zip(res.column_names, row))
        by_trace[d.pop("trace_id")].append(d)
    return by_trace


async def conversation_scores_by_thread(
    project_id: str, thread_ids: list[str]
) -> dict[str, list[dict]]:
    """`{thread: [score, …]}` of CONVERSATION-level scores (the C-row metric columns)."""
    if not thread_ids:
        return {}
    client = await get_async_client()
    res = await client.query(
        f"SELECT session_id, {_SCORE_COLS} "
        f"FROM scores FINAL WHERE project_id = {{p:String}} AND {_ONLINE} "
        "AND evaluation_level = 'CONVERSATION' AND session_id IN {t:Array(String)} ORDER BY name",
        parameters={"p": project_id, "t": thread_ids},
    )
    by_thread: dict[str, list[dict]] = defaultdict(list)
    for row in res.result_rows:
        d = dict(zip(res.column_names, row))
        by_thread[d.pop("session_id")].append(d)
    return by_thread


async def conversation_scores(project_id: str, thread_id: str) -> list[dict]:
    """One thread's CONVERSATION-level scores."""
    return (await conversation_scores_by_thread(project_id, [thread_id])).get(thread_id, [])


async def agent_trace_ids(project_id: str, agent_id: str, limit: int = 2000) -> list[dict]:
    """`[{trace_id, thread}]` for an agent's traces (newest first, capped). A trace is attributed
    by `_TRACE_AGENT` (matching how evaluation/failure-intel attribute runs); a trace
    with a conversation belongs to that thread, otherwise it is its own 1-turn thread. `agent_id`
    blank → every trace in the project (whole-project analysis)."""
    client = await get_async_client()
    having = f"HAVING {_TRACE_AGENT} = {{a:String}}" if agent_id else ""
    params: dict = {"p": project_id, "n": max(1, limit)}
    if agent_id:
        params["a"] = agent_id
    res = await client.query(
        f"""
        SELECT trace_id,
               if(max(conversation_id) != '', max(conversation_id), trace_id) AS thread,
               min(start_time) AS ts
        FROM events FINAL
        WHERE project_id = {{p:String}} AND {_REAL}
        GROUP BY trace_id
        {having}
        ORDER BY ts DESC
        LIMIT {{n:UInt32}}
        """,
        parameters=params,
    )
    return [{"trace_id": r[0], "thread": r[1]} for r in res.result_rows]


async def trace_agent_ids(project_id: str) -> set[str]:
    """Agent ids the USER declared as a turn/conversation owner — the Scenario / CI-gate / Traces
    agent pickers.

    Deliberately NOT `_TRACE_AGENT`: its last resort is "any span's agent", which files an ORPHAN
    fragment (a tool/chain span whose turn root was never exported — real production exporters
    drop them constantly) under whichever sub-agent label that span carried. `sessions_overview`
    hides those fragments as content-less 1-turn threads, so a picker built on `_TRACE_AGENT`
    offers sub-agents (`supervisor`, `agent_faq`) that own nothing the list can even show.
    Only the app-root span — `parent_span_id = ''` or an explicit `tracely.is_app_root` — is a
    declaration of "this agent owns this turn", so that is the only thing counted here.
    """
    client = await get_async_client()
    res = await client.query(
        "SELECT DISTINCT agent FROM "
        "(SELECT anyIf(agent_id, is_app_root) AS agent FROM events FINAL "
        f"WHERE project_id = {{p:String}} AND {_REAL} GROUP BY trace_id) WHERE agent != ''",
        parameters={"p": project_id},
    )
    return {r[0] for r in res.result_rows}


async def agent_ids_with_spans(project_id: str) -> set[str]:
    """Every agent id that still has a span — the keep-list for `repositories.agents_prune`.
    Includes internal recordings on purpose: any span at all means the agent is in use."""
    client = await get_async_client()
    res = await client.query(
        "SELECT DISTINCT agent_id FROM events FINAL "
        "WHERE project_id = {p:String} AND agent_id != '' AND is_deleted = 0",
        parameters={"p": project_id},
    )
    return {r[0] for r in res.result_rows}


async def _trace_ops_rows(project_id: str, trace_ids: list[str]) -> list[dict]:
    """Per-TRACE operational aggregates for meta-analysis: wall-clock ms, total tokens, errored
    tool calls. One row per (trace, metric); the matrix builder averages them per conversation,
    so `ops.latency_ms` reads as "average turn latency of this conversation"."""
    client = await get_async_client()
    res = await client.query(
        f"""
        SELECT trace_id,
               dateDiff('millisecond', min(start_time), max(coalesce(end_time, start_time))) AS ms,
               toUInt64(sum(arraySum(mapValues(usage_details))))                             AS tokens,
               countIf(type = 'TOOL' AND level = 'ERROR')                                    AS tool_errors
        FROM events FINAL
        WHERE project_id = {{p:String}} AND {_REAL} AND trace_id IN {{ids:Array(String)}}
        GROUP BY trace_id
        """,
        parameters={"p": project_id, "ids": trace_ids},
    )
    return [
        {"trace_id": r[0], "ops.latency_ms": float(r[1]), "ops.tokens": float(r[2]), "ops.tool_errors": float(r[3])}
        for r in res.result_rows
    ]


async def agent_score_rows(project_id: str, agent_id: str, max_traces: int = 2000) -> list[dict]:
    """Flat online-eval score rows for an agent, across ALL levels, for meta-analysis. Each row:
    `{conversation_id (thread), trace_id, metric_name, evaluation_level, value, string_value,
    verdict}`. Composes the trace lookup with the existing per-trace + per-thread score readers
    (so conversation-level scores — which carry no trace_id — are included via their thread).

    Also emits OPERATIONAL rows (`ops.latency_ms`, `ops.tokens`, `ops.tool_errors` per turn, and
    `ops.turns` per conversation) so the analysis can correlate quality with cost and speed —
    "low groundedness is the slow conversations" is exactly the kind of finding a score-only
    matrix cannot produce."""
    traces = await agent_trace_ids(project_id, agent_id, max_traces)
    if not traces:
        return []
    thread_of = {t["trace_id"]: t["thread"] for t in traces}
    trace_ids = list(thread_of)
    threads = list(dict.fromkeys(thread_of.values()))

    by_trace = await scores_by_trace(project_id, trace_ids)
    conv = await conversation_scores_by_thread(project_id, threads)

    rows: list[dict] = []
    for tid, scores in by_trace.items():
        thread = thread_of.get(tid, tid)
        for sc in scores:
            # scores_by_trace returns all levels for a trace; conversation-level rows have no
            # trace_id so they don't appear here — they come from conv below (deduped per thread).
            rows.append(
                {
                    "conversation_id": thread,
                    "trace_id": tid,
                    "metric_name": sc["name"],
                    "evaluation_level": sc["evaluation_level"],
                    "value": sc["value"],
                    "string_value": sc.get("string_value", ""),
                    "verdict": sc.get("verdict", ""),
                }
            )
    for thread, scores in conv.items():
        for sc in scores:
            rows.append(
                {
                    "conversation_id": thread,
                    "trace_id": None,
                    "metric_name": sc["name"],
                    "evaluation_level": sc["evaluation_level"],
                    "value": sc["value"],
                    "string_value": sc.get("string_value", ""),
                    "verdict": sc.get("verdict", ""),
                }
            )

    def ops_row(thread: str, tid: str | None, metric: str, value: float) -> dict:
        return {
            "conversation_id": thread, "trace_id": tid, "metric_name": metric,
            "evaluation_level": "OPS", "value": value, "string_value": "", "verdict": "",
        }

    for o in await _trace_ops_rows(project_id, trace_ids):
        thread = thread_of.get(o["trace_id"], o["trace_id"])
        for metric in ("ops.latency_ms", "ops.tokens", "ops.tool_errors"):
            rows.append(ops_row(thread, o["trace_id"], metric, o[metric]))
    turns: dict[str, int] = {}
    for thread in thread_of.values():
        turns[thread] = turns.get(thread, 0) + 1
    for thread, n in turns.items():
        rows.append(ops_row(thread, None, "ops.turns", float(n)))
    return rows


# ── search / stats / trends ───────────────────────────────────────────────────


async def search_threads(project_id: str, q: str, limit: int = 8) -> list[dict]:
    """Threads whose first user message matches `q` (case-insensitive), newest first. Reports
    the whole THREAD: first message, total turn count, latest trace."""
    client = await get_async_client()
    res = await client.query(
        """
        SELECT thread, argMin(ti, tmin) AS first_input,
               argMax(trace_id, tmax) AS last_trace, count() AS turns, max(tmax) AS last_ts
        FROM (
          SELECT trace_id,
                 if(max(conversation_id) != '', max(conversation_id), trace_id) AS thread,
                 argMinIf(input, start_time, input != '') AS ti,
                 positionCaseInsensitive(argMinIf(input, start_time, input != ''), {q:String}) > 0 AS matched,
                 min(start_time) AS tmin, max(coalesce(end_time, start_time)) AS tmax
          FROM events FINAL WHERE project_id = {p:String} AND internal_kind = '' GROUP BY trace_id
        )
        GROUP BY thread HAVING max(matched) > 0
        ORDER BY last_ts DESC LIMIT {n:UInt32}
        """,
        parameters={"p": project_id, "q": q, "n": max(limit, 0)},
    )
    return [
        {
            "thread": thread,
            "first_input": first_input,
            "last_trace": last_trace,
            "turns": int(turns),
        }
        for thread, first_input, last_trace, turns, _ in res.result_rows
    ]


async def stats_counts(project_id: str, advisory: Sequence[str] = ()) -> dict:
    """Headline counters for the dashboard: traces/spans, error traces, auto-eval failures
    (advisory evaluators' FAILs excluded, so `auto_failures` matches the per-trace verdict)."""
    client = await get_async_client()
    r = (
        await client.query(
            "SELECT uniqExact(trace_id), count() FROM events FINAL "
            "WHERE project_id = {p:String} AND internal_kind = ''",
            parameters={"p": project_id},
        )
    ).result_rows
    traces, spans = (int(r[0][0]), int(r[0][1])) if r else (0, 0)
    f = (
        await client.query(
            "SELECT uniqExact(trace_id) FROM events FINAL "
            "WHERE project_id = {p:String} AND level = 'ERROR' AND internal_kind = ''",
            parameters={"p": project_id},
        )
    ).result_rows
    failing = int(f[0][0]) if f else 0
    af = (
        await client.query(
            "SELECT uniqExact(trace_id) FROM scores FINAL WHERE project_id = {p:String} "
            f"AND {_ONLINE} AND verdict = 'FAIL' AND name NOT IN {{adv:Array(String)}}",
            parameters={"p": project_id, "adv": list(advisory)},
        )
    ).result_rows
    auto_failures = int(af[0][0]) if af else 0
    return {
        "traces": traces,
        "spans": spans,
        "failing_traces": failing,
        "auto_failures": auto_failures,
    }


_MS = "dateDiff('millisecond', start_time, coalesce(end_time, start_time))"


async def ops_metrics(project_id: str, days: int, *, window: _Window = None) -> dict:
    """Operational roll-up over the last `days` — the latency/throughput/cost view every
    observability tool shows: end-to-end trace latency p50/p95/p99, error rate, tokens and
    spend, broken out per day, per model, and by slowest span name.

    `GROUP BY … WITH ROLLUP` appends the grand-total row in the same scan (`d` = 1970-01-01,
    `model_id` = ''), so the headline numbers are real percentiles over the whole window and
    not an average of per-day percentiles — one query instead of two."""
    client = await get_async_client()

    daily_rows = (
        await client.query(
            """
            SELECT toDate(t0)                    AS d,
                   count()                       AS traces,
                   toUInt32(quantile(0.5)(ms))   AS p50,
                   toUInt32(quantile(0.95)(ms))  AS p95,
                   toUInt32(quantile(0.99)(ms))  AS p99,
                   countIf(errs > 0)             AS errors,
                   toUInt64(sum(tokens))         AS tokens,
                   toFloat64(sum(cost))          AS cost
            FROM (
                SELECT min(start_time) AS t0,
                       dateDiff('millisecond', min(start_time),
                                max(coalesce(end_time, start_time)))  AS ms,
                       countIf(level = 'ERROR')                       AS errs,
                       sum(arraySum(mapValues(usage_details)))        AS tokens,
                       sum(arraySum(mapValues(cost_details)))         AS cost
                FROM events FINAL
                WHERE project_id = {p:String} AND internal_kind = ''"""
            + _period(window)
            + """
                GROUP BY trace_id
            )
            GROUP BY d WITH ROLLUP ORDER BY d
            """,
            parameters={"p": project_id, "d": days, **_period_params(window)},
        )
    ).result_rows

    model_rows = (
        await client.query(
            f"""
            SELECT model_id,
                   count()                                                   AS calls,
                   toUInt32(quantile(0.5)(ms))                               AS p50,
                   toUInt32(quantile(0.95)(ms))                              AS p95,
                   toUInt32(ifNotFinite(quantileIf(0.5)(ttft, ttft > 0), 0)) AS ttft_p50,
                   countIf(level = 'ERROR')                                  AS errors,
                   toUInt64(sum(tokens))                                     AS tokens,
                   toUInt64(sum(in_tokens))                                  AS in_tokens,
                   toUInt64(sum(out_tokens))                                 AS out_tokens,
                   toFloat64(sum(cost))                                      AS cost
            FROM (
                SELECT model_id, level,
                       {_MS}                                                             AS ms,
                       dateDiff('millisecond', start_time, completion_start_time)        AS ttft,
                       arraySum(mapValues(usage_details))                                AS tokens,
                       usage_details['input']                                            AS in_tokens,
                       usage_details['output']                                           AS out_tokens,
                       arraySum(mapValues(cost_details))                                 AS cost
                FROM events FINAL
                WHERE project_id = {{p:String}} AND model_id != '' AND {_REAL}
                  {_period(window)}
            )
            GROUP BY model_id WITH ROLLUP ORDER BY calls DESC
            """,
            parameters={"p": project_id, "d": days, **_period_params(window)},
        )
    ).result_rows

    slow_rows = (
        await client.query(
            f"""
            SELECT name, type,
                   count()                       AS calls,
                   toUInt32(quantile(0.5)(ms))   AS p50,
                   toUInt32(quantile(0.95)(ms))  AS p95,
                   toUInt32(max(ms))             AS p_max,
                   countIf(level = 'ERROR')      AS errors
            FROM (SELECT name, type, level, {_MS} AS ms FROM events FINAL
                  WHERE project_id = {{p:String}} AND {_REAL}
                    {_period(window)})
            GROUP BY name, type ORDER BY p95 DESC LIMIT 8
            """,
            parameters={"p": project_id, "d": days, **_period_params(window)},
        )
    ).result_rows

    def _lat(r: Sequence) -> dict:
        return {
            "traces": int(r[1]),
            "p50": int(r[2]),
            "p95": int(r[3]),
            "p99": int(r[4]),
            "errors": int(r[5]),
            "tokens": int(r[6]),
            "cost": float(r[7]),
        }

    total = next((_lat(r) for r in daily_rows if str(r[0]) == "1970-01-01"), _lat([0] * 8))
    daily = [{"date": str(r[0]), **_lat(r)} for r in daily_rows if str(r[0]) != "1970-01-01"]

    def _model(r: Sequence) -> dict:
        return {
            "model": r[0],
            "calls": int(r[1]),
            "p50": int(r[2]),
            "p95": int(r[3]),
            "ttft_p50": int(r[4]),
            "errors": int(r[5]),
            "tokens": int(r[6]),
            "input_tokens": int(r[7]),
            "output_tokens": int(r[8]),
            "cost": float(r[9]),
        }

    models = [_model(r) for r in model_rows if r[0]]
    gen_total = next((_model(r) for r in model_rows if not r[0]), _model([""] + [0] * 9))

    return {
        "days": days,
        "summary": {
            **total,
            "error_rate": round(total["errors"] / total["traces"], 4) if total["traces"] else 0.0,
            "traces_per_day": round(total["traces"] / days, 1),
            "ttft_p50": gen_total["ttft_p50"],
            "llm_calls": gen_total["calls"],
            "cost_per_1k_traces": round(total["cost"] / total["traces"] * 1000, 2)
            if total["traces"]
            else 0.0,
        },
        "daily": daily,
        "models": models[:8],
        "slowest": [
            {
                "name": r[0],
                "type": r[1],
                "calls": int(r[2]),
                "p50": int(r[3]),
                "p95": int(r[4]),
                "max": int(r[5]),
                "errors": int(r[6]),
            }
            for r in slow_rows
        ],
    }


async def agent_metrics(
    project_id: str, days: int, advisory: Sequence[str] = ()
) -> list[dict]:
    """Attribute the entire trace to its root, including work done by child agents."""
    client = await get_async_client()
    res = await client.query(
        f"""
        SELECT owner_id AS agent_id, count() AS traces,
               countIf(trace_id IN (
                   SELECT trace_id FROM scores FINAL WHERE project_id = {{p:String}}
                   AND {_ONLINE} AND verdict = 'FAIL' AND name NOT IN {{adv:Array(String)}}
               )) AS failures,
               countIf(errs > 0) AS errors,
               toUInt64(quantile(0.5)(ms)) AS p50,
               toUInt64(quantile(0.95)(ms)) AS p95,
               toUInt64(sum(trace_tokens)) AS tokens
        FROM (
            SELECT trace_id, {_TRACE_AGENT} AS owner_id,
                   dateDiff('millisecond', min(start_time), max(coalesce(end_time, start_time))) AS ms,
                   countIf(level = 'ERROR') AS errs,
                   sum(arraySum(mapValues(usage_details))) AS trace_tokens
            FROM events FINAL
            WHERE project_id = {{p:String}} AND {_REAL}
            {_started_in("subtractDays(now(), {d:UInt32})")}
            GROUP BY trace_id
        )
        WHERE owner_id != ''
        GROUP BY owner_id ORDER BY traces DESC, owner_id
        """,
        parameters={"p": project_id, "d": days, "adv": list(advisory)},
    )
    return [dict(zip(res.column_names, row)) for row in res.result_rows]


async def version_metrics(
    project_id: str, agent_id: str, days: int, advisory: Sequence[str], candidates: Sequence[str]
) -> list[dict]:
    """Whole traces, with exactly one observed version belonging to the trace owner."""
    owner_version = "agent_id = {a:String} AND agent_version_id != ''"
    client = await get_async_client()
    res = await client.query(
        f"""
        SELECT version_id, count() AS traces, countIf(graded) AS evaluated,
               countIf(failed) AS failures, countIf(errs > 0) AS errors,
               toUInt64(quantile(0.5)(ms)) AS p50, toUInt64(quantile(0.95)(ms)) AS p95,
               toUInt64(sum(trace_tokens)) AS tokens, countIf(has_price) AS priced,
               toFloat64(sumOrNullIf(trace_cost, has_price)) AS cost,
               argMax(trace_id, (ts, trace_id)) AS latest_trace,
               nullIf(argMaxIf(trace_id, (ts, trace_id), failed), '') AS failing_trace,
               groupArrayIf(trace_id, trace_id IN {{candidates:Array(String)}}) AS candidates
        FROM (
            SELECT trace_id, {_TRACE_AGENT} AS owner_id,
                   minIf(agent_version_id, {owner_version}) AS version_id,
                   min(start_time) AS ts,
                   dateDiff('millisecond', ts, max(coalesce(end_time, start_time))) AS ms,
                   countIf(level = 'ERROR') AS errs,
                   sum(arraySum(mapValues(usage_details))) AS trace_tokens,
                   sum(arraySum(mapValues(cost_details))) AS trace_cost,
                   countIf(notEmpty(cost_details)) > 0 AND
                     countIf(arraySum(mapValues(usage_details)) > 0 AND empty(cost_details)) = 0 AS has_price
            FROM events FINAL
            WHERE project_id = {{p:String}} AND {_REAL} AND is_deleted = 0
            {_started_in("subtractDays(now(), {d:UInt32})", "now()")}
            GROUP BY trace_id
            HAVING owner_id = {{a:String}} AND uniqExactIf(agent_version_id, {owner_version}) = 1
        ) AS observed LEFT JOIN (
            SELECT trace_id, toUInt8(1) AS graded, max(verdict = 'FAIL') AS failed
            FROM scores FINAL WHERE project_id = {{p:String}} AND {_ONLINE} AND is_deleted = 0
              AND verdict IN ('PASS', 'FAIL') AND name NOT IN {{adv:Array(String)}}
            GROUP BY trace_id
        ) AS grades USING (trace_id)
        GROUP BY version_id ORDER BY max(ts) DESC, version_id
        """,
        parameters={
            "p": project_id,
            "a": agent_id,
            "d": days,
            "adv": list(advisory),
            "candidates": list(candidates),
        },
    )
    return [dict(zip(res.column_names, row)) for row in res.result_rows]


async def daily_trace_failures(
    project_id: str, days: int, advisory: Sequence[str] = (), *, window: _Window = None
) -> list[dict]:
    """Per-day trace + failing-trace counts, each trace dated by its FIRST span (so it counts on
    one day only, and failures<=traces); a trace 'failed' if it has any online EVAL FAIL on a
    non-advisory evaluator."""
    client = await get_async_client()
    rows = (
        await client.query(
            "SELECT d, count() AS traces, countIf(trace_id IN ("
            "  SELECT trace_id FROM scores FINAL WHERE project_id = {p:String} "
            f"  AND {_ONLINE} AND verdict = 'FAIL' AND name NOT IN {{adv:Array(String)}})) AS failures "
            "FROM (SELECT trace_id, toDate(min(start_time)) AS d FROM events FINAL "
            "WHERE project_id = {p:String} AND internal_kind = ''"
            + _period(window)
            + " GROUP BY trace_id) "
            "GROUP BY d ORDER BY d",
            parameters={"p": project_id, "d": days, **_period_params(window), "adv": list(advisory)},
        )
    ).result_rows
    return [{"date": str(d), "traces": int(t), "failures": int(f)} for d, t, f in rows]


async def trace_failure_totals(
    project_id: str, days: int, advisory: Sequence[str] = (), *, window: _Window = None
) -> tuple[int, int]:
    """(traces, traces with an online EVAL FAIL on a non-advisory evaluator) over the last `days`,
    windowed exactly as `daily_trace_failures` is, so the summary matches the chart above it and
    failures <= traces."""
    client = await get_async_client()
    rows = (
        await client.query(
            "SELECT uniqExact(trace_id), uniqExactIf(trace_id, trace_id IN ("
            "  SELECT trace_id FROM scores FINAL WHERE project_id = {p:String} "
            f"  AND {_ONLINE} AND verdict = 'FAIL' AND name NOT IN {{adv:Array(String)}})) "
            "FROM events FINAL "
            "WHERE project_id = {p:String} AND internal_kind = ''"
            + _period(window),
            parameters={"p": project_id, "d": days, **_period_params(window), "adv": list(advisory)},
        )
    ).result_rows
    return (int(rows[0][0]), int(rows[0][1])) if rows else (0, 0)


# ── ops ───────────────────────────────────────────────────────────────────────


async def store_health() -> float | None:
    """Check span reads and return disk free %, without scanning the entire store."""
    client = await get_async_client()
    await client.query("SELECT 1 FROM events FINAL WHERE is_deleted = 0 LIMIT 0")
    disks = (
        await client.query(
            "SELECT free_space, total_space FROM system.disks ORDER BY total_space DESC LIMIT 1"
        )
    ).result_rows
    free = 100.0 * float(disks[0][0]) / float(disks[0][1]) if disks and disks[0][1] else None
    return free
