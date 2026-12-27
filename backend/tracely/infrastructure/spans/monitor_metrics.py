"""Compare adjacent windows of live agent traces by last activity, as in rate alerts."""

from datetime import UTC, datetime, timedelta

from tracely.infrastructure import spans
from tracely.infrastructure.clickhouse import async_reader as ch
from tracely.infrastructure.spans import _pg, reads

_PG = f"""
WITH runs AS (
    SELECT t.trace_id, t.ts_max >= :cut AS recent, t.latency_ms, t.cost,
           bool_or(e.cost_details <> '{{}}'::jsonb) AND
           NOT bool_or((e.tokens > 0 OR e.model_id <> '')
               AND e.cost_details = '{{}}'::jsonb) AS priced
    FROM traces t JOIN events e USING (project_id, trace_id)
    WHERE t.project_id = :p AND t.agent_id = :a AND t.internal_kind = ''
      AND t.ts_max >= :lo AND t.ts_max < :hi
    GROUP BY t.project_id, t.trace_id
    HAVING bool_and(e.env = 'prod' AND e.scope_name <> 'tracely.simulation'
        AND lower(coalesce(e.metadata->>'tracely.sample', '')) NOT IN ('true', '1'))
), grades AS (
    SELECT trace_id, bool_or(verdict = 'FAIL') AS failed
    FROM scores WHERE project_id = :p AND {reads._ONLINE}
      AND verdict IN ('PASS', 'FAIL') AND name <> ALL(:adv)
      AND trace_id IN (SELECT trace_id FROM runs)
    GROUP BY trace_id
)
SELECT recent, count(*) AS count, {reads._pct(0.95, "latency_ms")} AS latency_ms,
       coalesce(avg(cost) FILTER (WHERE priced), 0) AS cost_usd,
       count(*) FILTER (WHERE priced) AS priced, count(failed) AS graded,
       count(*) FILTER (WHERE failed) AS failed
FROM runs LEFT JOIN grades USING (trace_id) GROUP BY recent
"""

# Match the bounded ClickHouse scan used by other monitors, across both windows.
_CH = f"""
WITH runs AS (
    SELECT trace_id, {ch._TRACE_AGENT} AS owner_id, max(coalesce(end_time, start_time)) AS last_ts,
           dateDiff('millisecond', min(start_time), last_ts) AS ms,
           sum(arraySum(mapValues(cost_details))) AS spend,
           countIf(notEmpty(cost_details)) > 0 AND
           countIf((arraySum(mapValues(usage_details)) > 0 OR model_id != '')
               AND empty(cost_details)) = 0 AS has_price
    FROM events FINAL WHERE project_id = {{p:String}} AND is_deleted = 0
      AND start_time >= fromUnixTimestamp64Milli({{scan:Int64}})
    GROUP BY trace_id
    HAVING owner_id = {{a:String}} AND last_ts >= fromUnixTimestamp64Milli({{lo:Int64}})
      AND last_ts < fromUnixTimestamp64Milli({{hi:Int64}})
      AND countIf(env != 'prod' OR internal_kind != '' OR scope_name = 'tracely.simulation'
          OR lower(metadata['tracely.sample']) IN ('true', '1')) = 0
)
SELECT last_ts >= fromUnixTimestamp64Milli({{cut:Int64}}) AS recent, count() AS count,
       floor(quantileExactInclusive(0.95)(ms)) AS latency_ms,
       ifNull(avgOrNullIf(spend, has_price), 0) AS cost_usd,
       countIf(has_price) AS priced, countIf(is_graded) AS graded, countIf(is_failed) AS failed
FROM runs LEFT JOIN (
    SELECT trace_id, toUInt8(1) AS is_graded, max(verdict = 'FAIL') AS is_failed
    FROM scores FINAL WHERE project_id = {{p:String}} AND {ch._ONLINE} AND is_deleted = 0
      AND verdict IN ('PASS', 'FAIL') AND name NOT IN {{adv:Array(String)}}
      AND trace_id IN (SELECT trace_id FROM runs)
    GROUP BY trace_id
) AS grades USING (trace_id)
GROUP BY recent
"""


async def windows(
    project_id: str, agent_id: str, now: datetime, minutes: int, advisory: list[str]
) -> tuple[dict, dict]:
    """Return current and previous metrics. Only compare costs of fully priced traces."""
    end = now if now.tzinfo else now.replace(tzinfo=UTC)
    delta = timedelta(minutes=minutes)
    bounds = {"lo": end - 2 * delta, "cut": end - delta, "hi": end}
    params = {"p": project_id, "a": agent_id, "adv": advisory}
    if spans.POSTGRES:
        rows = await _pg.aquery(_PG, {**params, **bounds})
    else:
        bounds["scan"] = end - 2 * ch.MONITOR_SCAN_WINDOWS * delta
        params.update({key: int(dt.timestamp() * 1000) for key, dt in bounds.items()})
        result = await (await ch.get_async_client()).query(_CH, parameters=params)
        rows = [dict(zip(result.column_names, row)) for row in result.result_rows]
    by_window = {bool(row.pop("recent")): row for row in rows}
    empty = dict(count=0, latency_ms=0, cost_usd=0, priced=0, graded=0, failed=0)
    return by_window.get(True, empty.copy()), by_window.get(False, empty)
