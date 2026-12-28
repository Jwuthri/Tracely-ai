"""Bounded aggregate features for production scenario review. No prompts or tool arguments."""

from tracely.infrastructure.spans import POSTGRES

_NEGATIVE = ("negative", "down", "thumbs_down", "-1", "dislike")


# Keep timing and price calculations off the common production scenario path.
# As in monitor_metrics, a trace with any unpriced model call has unknown cost.
_PG_TWIN = """
    min(start_time) AS started,
    CASE WHEN bool_and(end_time IS NOT NULL AND end_time >= start_time)
         THEN extract(epoch FROM max(end_time) - min(start_time)) * 1000 END AS elapsed,
    CASE WHEN bool_or(cost_details <> '{}'::jsonb)
             AND NOT bool_or((tokens > 0 OR model_id <> '') AND cost_details = '{}'::jsonb)
         THEN sum(cost) END AS usd,
"""
_CH_TWIN = """
    min(start_time) AS started,
    if(countIf(isNull(end_time) OR end_time < start_time) = 0,
       dateDiff('millisecond', min(start_time), max(end_time)), NULL) AS elapsed,
    if(countIf(notEmpty(cost_details)) > 0 AND
       countIf((arraySum(mapValues(usage_details)) > 0 OR model_id != '')
               AND empty(cost_details)) = 0, sum(arraySum(mapValues(cost_details))), NULL) AS usd,
"""


async def signals(project: str, ids: list[str], *, timing: bool = False) -> list[dict]:
    if not ids:
        return []
    if POSTGRES:
        from tracely.infrastructure.spans._pg import aquery

        return await aquery(
            """
            SELECT trace_id, count(*) AS spans,
            """
            + (_PG_TWIN if timing else "")
            + """
                   count(*) FILTER (WHERE type = 'TOOL') AS tools,
                   array_agg(DISTINCT md5(name)) FILTER (WHERE type = 'TOOL') AS tool_set,
                   count(*) FILTER (WHERE type = 'TOOL' AND level = 'ERROR') AS failed,
                   bool_or(type = 'TOOL' AND lower(name) LIKE '%refund%') AS refund,
                   bool_or(type = 'TOOL' AND lower(name) LIKE '%book%') AS booking,
                   bool_or(type = 'TOOL' AND lower(name) LIKE '%order%') AS orders,
                   bool_or(level = 'ERROR') AS error,
                   bool_or(lower(metadata->>'feedback') = ANY(:negative) OR
                           lower(metadata->>'tracely.metadata.feedback') = ANY(:negative) OR
                           lower(metadata->>'tracely.metadata.user.feedback') = ANY(:negative) OR
                           lower(metadata->>'user.feedback') = ANY(:negative)) AS negative,
                   count(DISTINCT nullif(agent_version_id, '')) AS versions,
                   max(nullif(agent_version_id, '')) AS version_key
            FROM events WHERE project_id = :p AND trace_id = ANY(:ids)
            GROUP BY trace_id
            HAVING bool_and(env = 'prod' AND internal_kind = '' AND name <> 'emulated.turn'
                       AND scope_name <> 'tracely.simulation'
                       AND lower(coalesce(metadata->>'tracely.sample', '')) NOT IN ('true', '1'))
               AND count(DISTINCT nullif(agent_id, '')) <= 1
            """,
            {"p": project, "ids": ids, "negative": list(_NEGATIVE)},
        )
    from tracely.infrastructure.clickhouse.client import get_async_client

    client = await get_async_client()
    result = await client.query(
        """
        SELECT trace_id, count() AS spans,
        """
        + (_CH_TWIN if timing else "")
        + """
               countIf(type = 'TOOL') AS tools,
               groupUniqArrayIf(lower(hex(MD5(name))), type = 'TOOL') AS tool_set,
               countIf(type = 'TOOL' AND level = 'ERROR') AS failed,
               countIf(type = 'TOOL' AND lower(name) LIKE '%refund%') > 0 AS refund,
               countIf(type = 'TOOL' AND lower(name) LIKE '%book%') > 0 AS booking,
               countIf(type = 'TOOL' AND lower(name) LIKE '%order%') > 0 AS orders,
               countIf(level = 'ERROR') > 0 AS error,
               countIf(lower(metadata['feedback']) IN {negative:Array(String)} OR
                       lower(metadata['tracely.metadata.feedback']) IN {negative:Array(String)} OR
                       lower(metadata['tracely.metadata.user.feedback']) IN {negative:Array(String)} OR
                       lower(metadata['user.feedback']) IN {negative:Array(String)}) > 0 AS negative,
               uniqExactIf(agent_version_id, agent_version_id != '') AS versions,
               max(agent_version_id) AS version_key
        FROM events FINAL WHERE is_deleted = 0 AND project_id = {p:String} AND trace_id IN {ids:Array(String)}
        GROUP BY trace_id
        HAVING countIf(env != 'prod' OR internal_kind != '' OR name = 'emulated.turn'
                   OR scope_name = 'tracely.simulation' OR is_sample != 0
                   OR lower(metadata['tracely.sample']) IN ('true', '1')) = 0
           AND uniqExactIf(agent_id, agent_id != '') <= 1
        """,
        parameters={"p": project, "ids": ids, "negative": list(_NEGATIVE)},
    )
    return [dict(zip(result.column_names, row)) for row in result.result_rows]
