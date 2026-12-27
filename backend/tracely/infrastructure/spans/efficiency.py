"""Application spend per successful conversation and possible retry costs.

Attribute a thread to the owner of its latest selected turn, as in sessions_overview.
Keep the grade joins outside the span aggregation so additional judges never duplicate
costs. Only per-agent aggregates and one example ID per agent leave the database.
"""

from datetime import datetime

from tracely.infrastructure import spans
from tracely.infrastructure.clickhouse import async_reader as ch
from tracely.infrastructure.spans import _pg, reads

# A possible retry repeats a failed, *finished* model operation under the same parent.
# Parallel calls and ordinary repetitions without an error are not evidence.
_ORDER = """PARTITION BY trace_id, parent_span_id, name, model_id, type
            ORDER BY start_time, span_id"""
_FAILED_END = "CASE WHEN level = 'ERROR' AND model_id <> '' AND name <> '' THEN end_time END"

_PG_TURNS = f"""
    SELECT trace_id, max(thread_id) AS thread, max(owner) AS owner_id, max(ts_max) AS last_ts,
           sum(cost) AS turn_cost, max(missing) AS gap, sum(is_retry) AS repeats,
           max(billable) AS has_calls, sum(CASE WHEN is_retry=1 THEN cost ELSE 0 END) AS repeat_cost,
           sum(CASE WHEN is_retry=1 THEN missing ELSE 0 END) AS repeat_gap
    FROM (
        SELECT trace_id, thread_id, owner, ts_max, cost, billable,
               CASE WHEN billable=1 AND unpriced THEN 1 ELSE 0 END AS missing,
               CASE WHEN lag({_FAILED_END}) OVER ({_ORDER}) <= start_time THEN 1 ELSE 0 END AS is_retry
        FROM (
            SELECT t.trace_id, t.thread_id, t.agent_id AS owner, t.ts_max, e.cost, e.parent_span_id,
                   e.name, e.model_id, e.type, e.level, e.start_time, e.end_time, e.span_id,
                   e.cost_details = '{{}}'::jsonb AS unpriced,
                   CASE WHEN e.model_id <> '' OR e.tokens>0 OR e.cost_details <> '{{}}'::jsonb
                        THEN 1 ELSE 0 END AS billable
            FROM traces t JOIN events e USING (project_id, trace_id)
            WHERE t.project_id=:p AND t.internal_kind='' AND t.ts_min >= :lo AND t.ts_min < :hi
        ) events_in_window
    ) calls GROUP BY trace_id
"""


_CH_TURNS = f"""
    SELECT trace_id, if(max(conversation_id)='', trace_id, max(conversation_id)) AS thread,
           {ch._TRACE_AGENT} AS owner_id, max(coalesce(end_time, start_time)) AS last_ts,
           max(billable) AS has_calls, sum(amount) AS turn_cost, max(missing) AS gap, sum(is_retry) AS repeats,
           sumIf(amount, is_retry=1) AS repeat_cost, sumIf(missing, is_retry=1) AS repeat_gap
    FROM (
        SELECT trace_id, conversation_id, agent_id, parent_span_id, is_app_root, internal_kind,
               start_time, end_time, toFloat64(arraySum(mapValues(cost_details))) AS amount,
               model_id != '' OR arraySum(mapValues(usage_details)) > 0 OR notEmpty(cost_details) AS billable,
               billable AND empty(cost_details) AS missing,
               if(lagInFrame({_FAILED_END}) OVER ({_ORDER}) <= start_time, 1, 0) AS is_retry
        FROM events FINAL WHERE project_id={{p:String}} AND is_deleted=0
        {ch._started_in("fromUnixTimestamp64Milli({lo:Int64})", "fromUnixTimestamp64Milli({hi:Int64})")}
    ) calls GROUP BY trace_id HAVING max(internal_kind)=''
"""


def _query(pg: bool) -> str:
    scores = ("scores WHERE project_id=:p AND name <> ALL(:adv)" if pg else
              "scores FINAL WHERE project_id={p:String} AND is_deleted=0 AND name NOT IN {adv:Array(String)}")
    owner = ("(array_agg(owner_id ORDER BY last_ts DESC, trace_id DESC))[1]" if pg else
             "argMax(owner_id, (last_ts, trace_id))")

    def example(key: str, value: str) -> str:
        if pg:
            return f"(array_agg({key} ORDER BY {value} DESC, {key} DESC))[1]"
        return f"argMax({key}, ({value}, {key}))"

    # Non-retry traces sort below even a zero-price or unpriced retry.
    example_cost = "CASE WHEN repeats>0 THEN repeat_cost ELSE -1 END"
    return f"""
    WITH turns AS ({_PG_TURNS if pg else _CH_TURNS}),
    grades AS (
        SELECT trace_id, session_id, evaluation_level,
               CASE WHEN verdict='FAIL' THEN 3 WHEN verdict='PASS' THEN 1 ELSE 2 END AS grade
        FROM {scores} AND {reads._ONLINE} AND verdict IN ('PASS','FAIL','ERROR','SKIP')
    ), threads AS (
        SELECT thread, {owner} AS agent, sum(turn_cost) AS spent, max(gap) AS incomplete,
               min(coalesce(turn_grade, 0)) AS least_grade, max(coalesce(turn_grade, 0)) AS worst_grade,
               sum(repeats) AS retries, sum(repeat_gap) AS unknown_retries,
               sum(repeat_cost) AS retried_usd, max({example_cost}) AS largest_retry,
               {example("trace_id", example_cost)} AS example_trace
        FROM turns LEFT JOIN (
            SELECT trace_id, max(grade) AS turn_grade FROM grades
            WHERE evaluation_level != 'CONVERSATION' GROUP BY trace_id
        ) turn_scores USING (trace_id)
        GROUP BY thread HAVING max(has_calls)=1
    ), assessed AS (
        SELECT threads.*,
               CASE WHEN worst_grade=3 OR thread_grade=3 THEN 3
                    WHEN worst_grade=2 OR thread_grade=2 THEN 2
                    WHEN least_grade=1 OR thread_grade=1 THEN 1 ELSE 0 END AS outcome
        FROM threads LEFT JOIN (
            SELECT session_id, max(grade) AS thread_grade FROM grades
            WHERE evaluation_level='CONVERSATION' GROUP BY session_id
        ) thread_scores ON threads.thread=thread_scores.session_id
    )
    SELECT agent, count(*) AS conversations,
           sum(CASE WHEN outcome=1 AND incomplete=0 THEN 1 ELSE 0 END) AS successes,
           sum(CASE WHEN outcome IN (1,3) AND incomplete=0 THEN 1 ELSE 0 END) AS eligible,
           sum(CASE WHEN outcome IN (1,3) AND incomplete=0 THEN spent ELSE 0 END) AS eligible_usd,
           sum(retries) AS retry_calls, sum(unknown_retries) AS retry_unpriced,
           sum(retried_usd) AS retry_usd, {example("example_trace", "largest_retry")} AS retry_trace
    FROM assessed GROUP BY agent
    """


def summarize(rows: list[dict], names: dict[str, str]) -> dict:
    totals = {key: sum(row[key] for row in rows) for key in (
        "conversations", "eligible", "successes", "eligible_usd",
        "retry_calls", "retry_unpriced", "retry_usd",
    )}

    def measures(row: dict) -> dict:
        return {
            **row,
            "per_success": (row["eligible_usd"] / row["successes"] if row["successes"] else None),
            "retry_usd": row["retry_usd"] if row["retry_calls"] > row["retry_unpriced"] else None,
        }

    groups = []
    for row in rows:
        agent = row["agent"]
        groups.append({
            **measures(row), "slug": names.get(agent, "Unknown agent" if agent else "Unassigned"),
            "retry_trace": row["retry_trace"] if row["retry_calls"] else None,
        })
    ranked = sorted((g for g in groups if g["eligible"]),
                    key=lambda g: (g["per_success"] is None, -(g["per_success"] or 0), -g["eligible_usd"], g["slug"]))
    retries = sorted((g for g in groups if g["retry_calls"]),
                     key=lambda g: (g["retry_usd"] is None, -(g["retry_usd"] or 0), -g["retry_calls"], g["slug"]))
    return {**measures(totals), "agents": ranked[:5], "retries": retries[:5]}


async def report(
    project_id: str, since: datetime, now: datetime, advisory: list[str], names: dict[str, str]
) -> dict:
    params = {"p": project_id, "adv": advisory}
    if spans.POSTGRES:
        rows = await _pg.aquery(_query(True), {**params, "lo": since, "hi": now})
    else:
        params.update(lo=int(since.timestamp() * 1000), hi=int(now.timestamp() * 1000))
        result = await (await ch.get_async_client()).query(_query(False), parameters=params)
        rows = [dict(zip(result.column_names, row)) for row in result.result_rows]
    return summarize(rows, names)
