"""Daily investigation cohorts. One observation per trace in each dimension.

A model cohort is a set of whole traces using that model alone. Never charge the
full latency or cost of a multi-model trace to several models. Version attribution
is restricted to the root agent, like the version comparison.
"""

from datetime import datetime, timedelta

from tracely.infrastructure import spans
from tracely.infrastructure.clickhouse import async_reader as ch
from tracely.infrastructure.spans import _pg, reads

PERCENTILES = {"p50": 0.5, "p95": 0.95, "p99": 0.99}
MAX_GROUPS = 10000


def _postgres(metric: str) -> str:
    quantity = {
        "traces": "1",
        "failures": f"(t.trace_id IN ({reads._FAILING}))::int",
        "errors": "t.has_error::int",
        "cost": "t.cost",
        "tokens": "t.tokens",
    }.get(metric, "t.latency_ms")
    stat = reads._pct(PERCENTILES[metric], "value") if metric in PERCENTILES else "sum(value)"
    return f"""
    WITH runs AS (
        SELECT t.trace_id, t.ts_min AS ts, t.agent_id AS owner, {quantity} AS value,
               min(e.model_id) FILTER (WHERE e.model_id <> '') AS model,
               count(DISTINCT e.model_id) FILTER (WHERE e.model_id <> '') > 1 AS mixed,
               CASE WHEN count(DISTINCT e.agent_version_id)
                   FILTER (WHERE e.agent_id=t.agent_id AND e.agent_version_id <> '') = 1
                 THEN max(e.agent_version_id) FILTER (WHERE e.agent_id=t.agent_id) END AS version
        FROM traces t JOIN events e USING (project_id, trace_id)
        WHERE t.project_id=:p AND t.internal_kind=''
          AND ((t.ts_min >= :lo AND t.ts_min < :hi) OR (t.ts_min >= :start AND t.ts_min < :end))
        GROUP BY t.project_id, t.trace_id
    )
    SELECT ts >= :start AS recent, dimension, owner_id, item, count(*) AS n,
           {stat} AS amount, (array_agg(trace_id ORDER BY value DESC, ts DESC, trace_id DESC))[1] AS example
    FROM runs CROSS JOIN LATERAL (VALUES
        ('total', '', ''), ('agent', owner, ''), ('version', owner, coalesce(version, '')),
        (CASE WHEN mixed THEN 'mixed' ELSE 'model' END, '',
         CASE WHEN mixed THEN '' ELSE coalesce(model, '') END)
    ) AS cohort(dimension, owner_id, item)
    GROUP BY 1,2,3,4 LIMIT {MAX_GROUPS + 1}
    """


def _time(name: str) -> str:
    return "fromUnixTimestamp64Milli({" + name + ":Int64})"


def _clickhouse(metric: str) -> str:
    quantity = {
        "traces": "toUInt8(1)",
        "failures": f"trace_id IN ({ch._FAILING} AND is_deleted = 0)",
        "errors": "max(level = 'ERROR')",
        "cost": "toFloat64(sum(arraySum(mapValues(cost_details))))",
        "tokens": "sum(arraySum(mapValues(usage_details)))",
    }.get(metric, "dateDiff('millisecond', min(start_time), max(coalesce(end_time, start_time)))")
    stat = (
        f"floor(quantileExactInclusive({PERCENTILES[metric]})(amount_per_trace))"
        if metric in PERCENTILES else "sum(amount_per_trace)"
    )
    return f"""
    WITH runs AS (
        SELECT trace_id, min(start_time) AS ts, {ch._TRACE_AGENT} AS owner,
               {quantity} AS amount_per_trace,
               groupUniqArrayIf(2)(model_id, model_id != '') AS models,
               groupUniqArrayIf((agent_id,agent_version_id), agent_version_id != '') AS versions
        FROM events FINAL WHERE project_id={{p:String}} AND is_deleted=0
          {ch._started_in(_time("lo"), _time("end"))}
        GROUP BY trace_id
        HAVING max(internal_kind)='' AND (ts < {_time("hi")} OR ts >= {_time("start")})
    ), cohorts AS (
        SELECT trace_id, ts, amount_per_trace,
               arrayFilter(v -> v.1 = owner, versions) AS owned,
               arrayJoin([('total', '', ''), ('agent',owner,''),
                    ('version',owner, if(length(owned)=1,owned[1].2,'')),
                    if(length(models)>1,('mixed','',''),('model','',models[1]))]) AS cohort
        FROM runs
    )
    SELECT ts >= {_time("start")} AS recent, cohort.1 AS dimension, cohort.2 AS owner_id,
           cohort.3 AS item, count() AS n, {stat} AS amount,
           argMax(trace_id, (amount_per_trace, ts, trace_id)) AS example
    FROM cohorts GROUP BY recent, cohort LIMIT {MAX_GROUPS + 1}
    """


async def groups(
    project_id: str, start: datetime, end: datetime, metric: str, advisory: list[str], offset: int = 1
) -> list[dict]:

    day = timedelta(days=offset)
    times = {"lo": start - day, "hi": end - day, "start": start, "end": end}
    params = {"p": project_id, "adv": advisory}
    if spans.POSTGRES:
        return await _pg.aquery(_postgres(metric), {**params, **times})
    params.update({k: int(v.timestamp() * 1000) for k, v in times.items()})
    result = await (await ch.get_async_client()).query(_clickhouse(metric), parameters=params)
    return [dict(zip(result.column_names, row)) for row in result.result_rows]
