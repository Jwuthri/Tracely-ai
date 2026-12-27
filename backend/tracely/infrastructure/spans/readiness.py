"""Compare same-window production with staging traces explicitly tagged for a candidate."""

from datetime import datetime, timedelta

from tracely.infrastructure import spans
from tracely.infrastructure.clickhouse import async_reader as ch
from tracely.infrastructure.spans import _pg, reads

# An environment or release tag on a child never admits a conflicting trace.
_PG = f"""
WITH runs AS (
    SELECT t.trace_id, min(e.env) AS environment, t.latency_ms AS ms, t.cost AS spend,
           bool_or(e.cost_details <> '{{}}'::jsonb) AND NOT bool_or(
             (e.tokens>0 OR e.model_id <> '') AND e.cost_details='{{}}'::jsonb) AS priced
    FROM traces t JOIN events e USING (project_id, trace_id)
    WHERE t.project_id=:p AND t.agent_id=:a AND t.internal_kind='' AND NOT t.has_emulated_turn
      AND t.ts_min>=:lo AND t.ts_min<:hi
    GROUP BY t.project_id, t.trace_id
    HAVING bool_and(e.scope_name <> 'tracely.simulation' AND
           lower(coalesce(e.metadata->>'tracely.sample','')) NOT IN ('true','1'))
      AND (bool_and(e.env='prod') OR
           (bool_and(e.env='staging') AND :ref <> '' AND
            bool_or(e.agent_id=:a AND e.metadata->>'tracely.agent.version'=:ref)
            AND NOT bool_or(e.agent_id=:a AND coalesce(e.metadata->>'tracely.agent.version','') NOT IN ('', :ref))))
), grades AS (
    SELECT trace_id, bool_or(verdict='FAIL') AS failed,
           bool_or(verdict='PASS') AND NOT bool_or(verdict IN ('ERROR','SKIP')) AS passed
    FROM scores WHERE project_id=:p AND {reads._ONLINE} AND name <> ALL(:adv)
      AND trace_id IN (SELECT trace_id FROM runs) GROUP BY trace_id
)
SELECT environment, count(*) AS traces, count(*) FILTER (WHERE failed OR passed) AS graded,
       count(*) FILTER (WHERE failed) AS failed, {reads._pct(0.95, "ms")} AS p95,
       count(*) FILTER (WHERE priced) AS priced, avg(spend) FILTER (WHERE priced) AS cost
FROM runs LEFT JOIN grades USING (trace_id) GROUP BY environment
"""

_CH = f"""
WITH runs AS (
    SELECT trace_id, {ch._TRACE_AGENT} AS owner, min(env) AS cohort,
           dateDiff('millisecond',min(start_time),max(coalesce(end_time,start_time))) AS ms,
           sum(arraySum(mapValues(cost_details))) AS spend,
           countIf(notEmpty(cost_details))>0 AND countIf(
             (arraySum(mapValues(usage_details))>0 OR model_id!='') AND empty(cost_details))=0 AS known
    FROM events FINAL WHERE project_id={{p:String}} AND is_deleted=0
    {ch._started_in("fromUnixTimestamp64Milli({lo:Int64})", "fromUnixTimestamp64Milli({hi:Int64})")}
    GROUP BY trace_id
    HAVING owner={{a:String}} AND countIf(internal_kind!='' OR name='emulated.turn'
      OR scope_name='tracely.simulation' OR lower(metadata['tracely.sample']) IN ('true','1'))=0
      AND (countIf(env!='prod')=0 OR
        (countIf(env!='staging')=0 AND {{ref:String}}!='' AND
         countIf(agent_id={{a:String}} AND metadata['tracely.agent.version']={{ref:String}})>0 AND
         countIf(agent_id={{a:String}} AND metadata['tracely.agent.version'] NOT IN ('',{{ref:String}}))=0))
)
SELECT cohort AS environment,count() AS traces,countIf(has_failure OR passed) AS graded,countIf(has_failure) AS failed,
       floor(quantileExactInclusive(0.95)(ms)) AS p95,countIf(known) AS priced,avgOrNullIf(spend,known) AS cost
FROM runs LEFT JOIN (
    SELECT trace_id,max(verdict='FAIL') AS has_failure,
           max(verdict='PASS') AND countIf(verdict IN ('ERROR','SKIP'))=0 AS passed
    FROM scores FINAL WHERE project_id={{p:String}} AND {ch._ONLINE} AND is_deleted=0
      AND name NOT IN {{adv:Array(String)}} AND trace_id IN (SELECT trace_id FROM runs)
    GROUP BY trace_id
) AS grades USING (trace_id) GROUP BY cohort
"""


async def environments(
    project: str, agent: str, ref: str, now: datetime, advisory: list[str]
) -> dict:
    bounds = {"lo": now - timedelta(days=7), "hi": now}
    params = dict(p=project, a=agent, ref=ref, adv=advisory)
    if spans.POSTGRES:
        rows = await _pg.aquery(_PG, {**params, **bounds})
    else:
        params.update({key: int(dt.timestamp() * 1000) for key, dt in bounds.items()})
        result = await (await ch.get_async_client()).query(_CH, parameters=params)
        rows = list(result.named_results())
    return {r["environment"]: r for r in rows}
