"""Cost attribution in the selected range and the current UTC calendar month.

Read each store once per source. Application calls belong to the trace owner and
start date, even when a child model call crosses midnight. Judges use score time.
"""

from datetime import datetime

from tracely.infrastructure import spans
from tracely.infrastructure.clickhouse import async_reader as ch
from tracely.infrastructure.spans import _pg, reads

# Only reprice calls where both the original amount and the token breakdown
# are known. A reported zero is a valid amount. Total-only usage cannot be
# split between two hypothetical rates.
_PG_COMPARABLE = "e.cost_details <> '{}'::jsonb AND e.input_tokens + e.output_tokens > 0"
_CH_COMPARABLE = "notEmpty(cost_details) AND usage_details['input'] + usage_details['output'] > 0"

_PG_MONTHLY = """t.ts_min >= :month AND NOT t.has_emulated_turn AND t.env NOT IN ('sample', 'demo')
        AND NOT EXISTS (
            SELECT 1 FROM events s WHERE s.project_id = t.project_id AND s.trace_id = t.trace_id
              AND (s.scope_name = 'tracely.simulation' OR s.env IN ('sample', 'demo')
                   OR lower(s.metadata->>'tracely.sample') IN ('true', '1'))
        )"""

_PG_APP = f"""
SELECT t.agent_id, e.model_id AS model, t.ts_min >= :since AND t.ts_min < :until AS selected,
       {_PG_MONTHLY} AS monthly,
       count(*) AS calls, sum(e.tokens)::bigint AS tokens,
       count(*) FILTER (WHERE e.cost_details = '{{}}'::jsonb) AS unpriced_calls,
       count(*) FILTER (WHERE e.cost_details = '{{}}'::jsonb AND e.tokens = 0) AS missing_tokens,
       count(*) FILTER (WHERE {_PG_COMPARABLE}) AS split_calls,
       coalesce(sum(e.input_tokens) FILTER (WHERE {_PG_COMPARABLE}), 0)::bigint AS split_input,
       coalesce(sum(e.output_tokens) FILTER (WHERE {_PG_COMPARABLE}), 0)::bigint AS split_output,
       coalesce(sum(e.cost) FILTER (WHERE {_PG_COMPARABLE}), 0) AS split_usd,
       coalesce(sum(e.cost) FILTER (WHERE e.cost_details ? 'reported'), 0) AS reported_usd,
       coalesce(sum(e.cost) FILTER (WHERE NOT e.cost_details ? 'reported'), 0) AS estimated_usd
FROM traces t JOIN events e USING (project_id, trace_id)
WHERE t.project_id = :p AND t.internal_kind = '' AND t.ts_min >= :lo AND t.ts_min < :hi
  AND (e.model_id <> '' OR e.tokens > 0 OR e.cost_details <> '{{}}'::jsonb)
GROUP BY 1, 2, 3, 4
"""

_PG_EVAL = f"""
SELECT coalesce(metadata->>'eval.model', '') AS model,
       created_at >= :since AND created_at < :until AS selected, created_at >= :month AS monthly,
       count(*) AS runs, sum({reads._meta_int("eval.input_tokens")})::bigint AS input_tokens,
       sum({reads._meta_int("eval.output_tokens")})::bigint AS output_tokens
FROM scores WHERE project_id = :p AND {reads._ONLINE} AND metadata ? 'eval.total_tokens'
  AND created_at >= :lo AND created_at < :hi
GROUP BY 1, 2, 3
"""


def _time(name: str) -> str:
    return "fromUnixTimestamp64Milli({" + name + ":Int64})"


_CH_APP = f"""
SELECT owner_id AS agent_id, model_id AS model, ts >= {_time("since")} AND ts < {_time("until")} AS selected,
       ts >= {_time("month")} AND NOT synthetic AS monthly,
       count() AS calls, sum(arraySum(mapValues(usage_details))) AS tokens,
       countIf(empty(cost_details)) AS unpriced_calls,
       countIf(empty(cost_details) AND arraySum(mapValues(usage_details)) = 0) AS missing_tokens,
       countIf({_CH_COMPARABLE}) AS split_calls,
       sumIf(usage_details['input'], {_CH_COMPARABLE}) AS split_input,
       sumIf(usage_details['output'], {_CH_COMPARABLE}) AS split_output,
       sumIf(arraySum(mapValues(cost_details)), {_CH_COMPARABLE}) AS split_usd,
       sumIf(arraySum(mapValues(cost_details)), mapContains(cost_details, 'reported')) AS reported_usd,
       sumIf(arraySum(mapValues(cost_details)), NOT mapContains(cost_details, 'reported')) AS estimated_usd
FROM events FINAL INNER JOIN (
    SELECT trace_id, {ch._TRACE_AGENT} AS owner_id, min(start_time) AS ts,
           countIf(scope_name = 'tracely.simulation' OR name = 'emulated.turn'
                   OR env IN ('demo', 'sample') OR lower(metadata['tracely.sample']) IN ('true','1')) > 0 AS synthetic
    FROM events FINAL WHERE project_id = {{p:String}} AND is_deleted = 0
    {ch._window_prune(_time("lo"), _time("hi"))}
    GROUP BY trace_id
    HAVING ts >= {_time("lo")} AND ts < {_time("hi")} AND max(internal_kind) = ''
) owners USING (trace_id)
WHERE project_id = {{p:String}} AND is_deleted = 0
{ch._window_prune(_time("lo"), _time("hi"))}
AND (model_id != '' OR arraySum(mapValues(usage_details)) > 0 OR notEmpty(cost_details))
GROUP BY owner_id, model_id, selected, monthly
"""

_CH_EVAL = f"""
SELECT metadata['eval.model'] AS model, created_at >= {_time("since")} AND created_at < {_time("until")} AS selected,
       created_at >= {_time("month")} AS monthly, count() AS runs,
       sum(toUInt64OrZero(metadata['eval.input_tokens'])) AS input_tokens,
       sum(toUInt64OrZero(metadata['eval.output_tokens'])) AS output_tokens
FROM scores FINAL WHERE project_id = {{p:String}} AND is_deleted = 0 AND {ch._ONLINE}
  AND mapContains(metadata, 'eval.total_tokens')
  AND created_at >= {_time("lo")} AND created_at < {_time("hi")}
GROUP BY model, selected, monthly
"""


async def usage(
    project_id: str, since: datetime, month: datetime, now: datetime,
    *, until: datetime | None = None,
) -> tuple[list[dict], list[dict]]:
    # A historical selection may be years away from the budget month. Keep the
    # two bounded reads disjoint instead of scanning every trace in the gap.
    if until is not None and until < month:
        selected, selected_judges = await usage(project_id, since, month, until)
        monthly, monthly_judges = await usage(project_id, month, month, now)
        for row in (*monthly, *monthly_judges):
            row["selected"] = False
        return selected + monthly, selected_judges + monthly_judges
    dates = {"since": since, "until": until or now, "month": month, "lo": min(since, month), "hi": now}
    if spans.POSTGRES:
        params = {"p": project_id, **dates}
        return await _pg.aquery(_PG_APP, params), await _pg.aquery(_PG_EVAL, params)
    client = await ch.get_async_client()
    params = {"p": project_id, **{k: int(v.timestamp() * 1000) for k, v in dates.items()}}

    async def query(sql: str) -> list[dict]:
        result = await client.query(sql, parameters=params)
        return [dict(zip(result.column_names, row)) for row in result.result_rows]

    return await query(_CH_APP), await query(_CH_EVAL)
