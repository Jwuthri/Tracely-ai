"""Answer one metrics query: names in, numbers from the span store, names out."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from tracely.domain.metrics import MetricQuery, bucket_length, resolve_bucket, timeline
from tracely.infrastructure.db import dashboards as db
from tracely.infrastructure.spans import metrics
from tracely.services.advisory import advisory_score_names

_BLANK = {"version": "No single version", "model": "No model", "tool": "No tool"}


async def _names(s: AsyncSession, project_id: str, used: set[str]) -> dict[str, dict[str, str]]:
    names: dict[str, dict[str, str]] = {}
    if "agent" in used:
        names["agent"] = await db.agent_names(s, project_id)
    if "version" in used:
        names["version"] = {
            id: f"{slug} · {label}" for id, (slug, label) in (await db.version_names(s, project_id)).items()
        }
    return names


def _ids(q: MetricQuery, names: dict[str, dict[str, str]]) -> MetricQuery:
    """Spans hold agent and version ids. People filter by name, so accept both."""
    filters = []
    for f in q.filters:
        known = names.get(f.dimension)
        if known:
            wanted = set(f.values)
            ids = [id for id, name in known.items() if name in wanted or name.split(" · ", 1)[-1] in wanted]
            f = f.model_copy(update={"values": [*f.values, *ids]})
        filters.append(f)
    return q.model_copy(update={"filters": filters})


async def answer(
    s: AsyncSession, project_id: str, q: MetricQuery, window: tuple[datetime, datetime]
) -> dict:
    start, end = window
    bucket = resolve_bucket(q.bucket, start, end)
    names = await _names(s, project_id, {x.dimension for x in (*q.filters, *q.group_by)})
    await s.close()  # the query can take seconds and must not hold this connection too
    found = await metrics.query(
        project_id, _ids(q, names), window, bucket, await advisory_score_names(project_id)
    )
    times = [] if bucket == "none" else timeline(bucket, start, end)
    # A bucket with no samples is a real zero for a count or a sum, and unknown for the rest.
    quiet = {"value": 0 if q.aggregation in ("count", "sum") else None, "samples": 0}
    if q.measure == "cost":
        quiet["unpriced"] = 0
    series = []
    for row in found["series"]:
        points = row.pop("points")
        row["group"] = [] if row["other"] else [
            {"dimension": g.dimension, **({"key": g.key} if g.key else {}), "value": value,
             "label": names.get(g.dimension, {}).get(value, value) or _BLANK.get(g.dimension, "Not recorded")}
            for g, value in zip(q.group_by, row["group"])
        ]
        row["points"] = [{"at": t, **points.get(t, quiet)} for t in times]
        series.append(row)
    shown = sum(not row["other"] for row in series) if q.group_by else 0
    return {
        "project_id": project_id,
        "measure": q.measure,
        "aggregation": q.aggregation,
        "unit": q.unit,
        "start": start,
        "end": end,
        "bucket": bucket,
        "buckets": [
            {"at": t, "partial": t < start or t + bucket_length(bucket) > end} for t in times
        ],
        "total": found["total"],
        "groups": {"total": found["groups"], "shown": shown, "in_other": found["groups"] - shown},
        "overlapping": q.overlapping,
        "series": series,
    }
