"""Workspace-scoped rollout evidence. A version registration alone is not a deployment."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from tracely.api.advisory import advisory_score_names
from tracely.api.auth import get_project_id
from tracely.api.trend_window import bounds
from tracely.infrastructure.db import agent_queries
from tracely.infrastructure.db.session import get_session
from tracely.infrastructure.spans import releases

router = APIRouter(prefix="/api")


def pair_versions(rows: list[dict], labels: dict, end: datetime) -> list[dict]:
    groups = defaultdict(list)
    for row in rows:
        key = row["owner"], row["version"]
        if key in labels:
            groups[row["owner"]].append({**row, "label": labels[key][1]})

    items = []
    for owner, values in groups.items():
        new = [r for r in values if r["recent"]]
        old = [r for r in values if not r["recent"]]
        # Don't manufacture a sequence when versions started simultaneously.
        if len(new) != 1:
            continue
        after = new[0]
        before = max(old, key=lambda r: r["traces"], default=None)
        cut = datetime.fromtimestamp(after["cut"] / 1000, UTC)
        duration = min(end - cut, timedelta(days=7))
        items.append(
            {
                "agent_id": owner,
                "agent": labels[(owner, after["version"])][0],
                "start": cut - duration,
                "cut": cut,
                "end": cut + duration,
                "before": before,
                "after": after,
            }
        )
    return items


@router.get("/trends/releases")
async def release_health(
    start: datetime,
    end: datetime,
    project_id: str = Depends(get_project_id),
    session: AsyncSession = Depends(get_session),
) -> dict:
    lo, hi = bounds(start, end)["window"]
    rows = await releases.cohorts(project_id, lo, hi, await advisory_score_names(project_id))
    if len(rows) > 2000:
        raise HTTPException(422, "Too many versions. Choose a shorter time range.")
    ids = {r["version"] for r in rows}
    labels = {}
    if ids:
        result = await agent_queries.versions_with_agent(session, project_id, ids)
        labels = {(aid, v.id): (slug, v.label or v.config_hash) for aid, slug, v in result}
    return {"project_id": project_id, "items": pair_versions(rows, labels, hi)}
