"""Release comparisons over production traces only, grouped by root agent.

For each agent, find the most recently introduced version in the selected period.
Use equal windows on either side of its first production trace, at most a week.
Allow one week of lookback before the selection for the baseline. Earlier versions
still getting traffic after a rollout don't contribute to the new version.
"""

from datetime import datetime, timedelta

from tracely.infrastructure import spans
from tracely.infrastructure.clickhouse import async_reader as ch
from tracely.infrastructure.spans import _pg, reads

# A failed check is decisive. Errors/skips alongside passes don't establish success.
_PG = f"""
WITH runs AS (
    SELECT t.trace_id, t.agent_id AS owner, floor(extract(epoch FROM t.ts_min) * 1000)::bigint AS ts,
           t.latency_ms AS ms, t.has_error AS errored, t.cost AS spend,
           min(e.agent_version_id) FILTER (
               WHERE e.agent_id=t.agent_id AND e.agent_version_id <> '') AS version,
           bool_or(e.cost_details <> '{{}}'::jsonb) AND NOT bool_or(
               (e.tokens>0 OR e.model_id <> '') AND e.cost_details = '{{}}'::jsonb) AS priced
    FROM traces t JOIN events e USING (project_id, trace_id)
    WHERE t.project_id=:p AND t.agent_id <> '' AND t.internal_kind=''
      AND t.ts_min >= :lo AND t.ts_min < :hi AND NOT t.has_emulated_turn
    GROUP BY t.project_id, t.trace_id
    HAVING count(DISTINCT e.agent_version_id) FILTER (
        WHERE e.agent_id=t.agent_id AND e.agent_version_id <> '') = 1
      AND bool_and(e.env='prod' AND e.scope_name <> 'tracely.simulation'
          AND lower(coalesce(e.metadata->>'tracely.sample','')) NOT IN ('true','1'))
), grades AS (
    SELECT trace_id, bool_or(verdict='FAIL') AS failed,
           bool_or(verdict='PASS') AND NOT bool_or(verdict IN ('ERROR','SKIP')) AS passed
    FROM scores WHERE project_id=:p AND {reads._ONLINE} AND name <> ALL(:adv)
      AND trace_id IN (SELECT trace_id FROM runs)
    GROUP BY trace_id
), observed AS (
    SELECT *, min(ts) OVER (PARTITION BY owner, version) AS seen FROM runs
), periods AS (
    SELECT *, max(seen) OVER (PARTITION BY owner) AS cut FROM observed
)
SELECT owner, version, cut, seen=cut AS recent, count(*) AS traces,
       count(*) FILTER (WHERE failed OR passed) AS evaluated,
       count(*) FILTER (WHERE failed) AS failures, count(*) FILTER (WHERE errored) AS errors,
       {reads._pct(0.95, "ms")} AS p95, count(*) FILTER (WHERE priced) AS priced_count,
       avg(spend) FILTER (WHERE priced) AS mean_cost,
       (array_agg(trace_id ORDER BY coalesce(failed,false) DESC, errored DESC,
                   ms DESC, trace_id))[1] AS example
FROM periods LEFT JOIN grades USING (trace_id)
WHERE cut >= :start_ms AND ts >= cut - least(:end_ms-cut, 604800000)
  AND ts < cut + 604800000 AND (ts < cut OR seen=cut)
GROUP BY owner, version, cut, seen
ORDER BY cut DESC, owner, traces DESC, version LIMIT 2001
"""

_CH = f"""
WITH runs AS (
    SELECT trace_id, {ch._TRACE_AGENT} AS owner,
           toUnixTimestamp64Milli(min(start_time)) AS ts,
           dateDiff('millisecond',min(start_time),max(coalesce(end_time,start_time))) AS ms,
           max(level='ERROR') AS errored, sum(arraySum(mapValues(cost_details))) AS spend,
           arrayFilter(v -> v.1=owner,
               groupUniqArrayIf((agent_id,agent_version_id),agent_version_id!='')) AS versions,
           versions[1].2 AS version,
           countIf(notEmpty(cost_details))>0 AND countIf(
               (arraySum(mapValues(usage_details))>0 OR model_id!='') AND empty(cost_details))=0 AS priced
    FROM events FINAL WHERE project_id={{p:String}} AND is_deleted=0
    {ch._started_in("fromUnixTimestamp64Milli({lo:Int64})", "fromUnixTimestamp64Milli({hi:Int64})")}
    GROUP BY trace_id
    HAVING owner!='' AND length(versions)=1 AND countIf(env!='prod' OR internal_kind!=''
        OR name='emulated.turn' OR scope_name='tracely.simulation'
        OR lower(metadata['tracely.sample']) IN ('true','1'))=0
), observed AS (
    SELECT *, min(ts) OVER (PARTITION BY owner, version) AS seen FROM runs
), periods AS (
    SELECT *, max(seen) OVER (PARTITION BY owner) AS cut FROM observed
)
SELECT owner, version, cut, seen=cut AS recent, count() AS traces,
       countIf(failed OR passed) AS evaluated, countIf(failed) AS failures,
       countIf(errored) AS errors, floor(quantileExactInclusive(0.95)(ms)) AS p95,
       countIf(priced) AS priced_count, avgOrNullIf(spend,priced) AS mean_cost,
       argMax(trace_id,(failed,errored,ms,trace_id)) AS example
FROM periods LEFT JOIN (
    SELECT trace_id, max(verdict='FAIL') AS failed,
           max(verdict='PASS') AND countIf(verdict IN ('ERROR','SKIP'))=0 AS passed
    FROM scores FINAL WHERE project_id={{p:String}} AND {ch._ONLINE} AND is_deleted=0
      AND name NOT IN {{adv:Array(String)}} AND trace_id IN (SELECT trace_id FROM runs)
    GROUP BY trace_id
) AS grades USING (trace_id)
WHERE cut >= {{start_ms:Int64}} AND ts >= cut-least({{end_ms:Int64}}-cut,604800000)
  AND ts < cut+604800000 AND (ts < cut OR seen=cut)
GROUP BY owner, version, cut, seen
ORDER BY cut DESC, owner, traces DESC, version LIMIT 2001
"""


async def cohorts(
    project_id: str, start: datetime, end: datetime, advisory: list[str]
) -> list[dict]:
    lo = start - timedelta(days=7)
    params = dict(
        p=project_id,
        adv=advisory,
        start_ms=int(start.timestamp() * 1000),
        end_ms=int(end.timestamp() * 1000),
    )
    if spans.POSTGRES:
        return await _pg.aquery(_PG, {**params, "lo": lo, "hi": end})
    params.update(lo=int(lo.timestamp() * 1000), hi=params["end_ms"])
    result = await (await ch.get_async_client()).query(_CH, parameters=params)
    return [dict(zip(result.column_names, row)) for row in result.result_rows]
