"""Select whole traces like Trends. On Postgres, refresh rollups with the estimate writes."""

import json
from datetime import datetime

from sqlalchemy import Connection, text

from tracely.infrastructure.clickhouse import async_reader as ch
from tracely.infrastructure.clickhouse.client import get_client
from tracely.infrastructure.spans import rollup
from tracely.infrastructure.spans.spending import _PG_MONTHLY, _time
from tracely.otel.usage import CACHE_READ_KEY, CACHE_WRITE_KEY

MAX_SCAN = 5000

_PG = text(f"""
SELECT e.trace_id, e.span_id, e.model_id, e.usage_details,
       e.metadata->>'{CACHE_READ_KEY}' AS cached, e.metadata->>'{CACHE_WRITE_KEY}' AS written,
       {_PG_MONTHLY} AS monthly
FROM traces t JOIN events e USING (project_id, trace_id)
WHERE t.project_id = :p AND t.internal_kind = '' AND t.ts_min >= :lo AND t.ts_min < :hi
  AND e.cost_details = '{{}}'::jsonb AND e.cost = 0 AND e.model_id <> '' AND e.tokens > 0
ORDER BY e.trace_id, e.span_id LIMIT {MAX_SCAN + 1}
""")

_CH = f"""
SELECT trace_id, span_id, model_id, usage_details,
       metadata['{CACHE_READ_KEY}'] AS cached, metadata['{CACHE_WRITE_KEY}'] AS written,
       ts >= {_time("month")} AND NOT synthetic AS monthly
FROM events FINAL INNER JOIN (
    SELECT trace_id, min(start_time) AS ts,
           countIf(scope_name = 'tracely.simulation' OR name = 'emulated.turn'
                   OR env IN ('demo', 'sample') OR lower(metadata['tracely.sample']) IN ('true','1')) > 0 AS synthetic
    FROM events FINAL WHERE project_id = {{p:String}} AND is_deleted = 0
    {ch._window_prune(_time("lo"), _time("hi"))}
    GROUP BY trace_id
    HAVING ts >= {_time("lo")} AND ts < {_time("hi")} AND max(internal_kind) = ''
) owners USING (trace_id)
WHERE project_id = {{p:String}} AND is_deleted = 0
{ch._window_prune(_time("lo"), _time("hi"))}
AND empty(cost_details) AND model_id != '' AND arraySum(mapValues(usage_details)) > 0
ORDER BY trace_id, span_id LIMIT {MAX_SCAN + 1}
"""


def candidates(conn: Connection | None, project: str, start: datetime, end: datetime, month: datetime) -> list:
    times = {"lo": start, "hi": end, "month": month}
    if conn is not None:
        rows = conn.execute(_PG, {"p": project, **times}).mappings()
        return [dict(row) for row in rows]
    params = {k: int(v.timestamp() * 1000) for k, v in times.items()}
    with get_client() as client:
        result = client.query(_CH, parameters={"p": project, **params})
        return list(result.named_results())


def apply(conn: Connection, project: str, updates: list[dict]) -> bool:
    """The caller holds the per-trace locks and must roll back any partial match."""
    rows = conn.execute(text("""
        UPDATE events e SET cost_details = r.details, cost = r.amount
        FROM jsonb_to_recordset(CAST(:batch AS jsonb)) AS r(
          trace_id text, span_id text, details jsonb, amount double precision)
        WHERE e.project_id = :p AND e.trace_id = r.trace_id AND e.span_id = r.span_id
          AND e.cost_details = '{}'::jsonb AND e.cost = 0
        RETURNING e.trace_id
    """), {"p": project, "batch": json.dumps(updates)}).scalars().all()
    if len(rows) != len(updates):
        return False
    rollup.refresh(conn, project, rows)
    return True
