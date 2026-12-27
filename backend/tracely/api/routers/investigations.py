"""Investigate a UTC chart bucket against the same hours one day earlier."""

from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import AwareDatetime
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tracely.api.advisory import advisory_score_names
from tracely.api.auth import get_project_id
from tracely.infrastructure.db.models import Agent, AgentVersion
from tracely.infrastructure.db.session import get_session
from tracely.infrastructure.spans import investigations
from tracely.services.investigations import compare

router = APIRouter(prefix="/api")
Metric = Literal["traces", "failures", "errors", "tokens", "cost", "p50", "p95", "p99"]


@router.get("/trends/investigation")
async def investigate(
    response: Response, start: AwareDatetime, end: AwareDatetime, metric: Metric,
    offset: int = Query(1, ge=1, le=90),
    x_expected_project: str | None = Header(None),
    project_id: str = Depends(get_project_id),
    session: AsyncSession = Depends(get_session),
) -> dict:
    response.headers["Cache-Control"] = "private, no-store"
    if x_expected_project is not None and x_expected_project != project_id:
        raise HTTPException(409, "Workspace changed. Reload this page.")
    start, end = start.astimezone(UTC), end.astimezone(UTC)
    now = datetime.now(UTC)
    if start > now + timedelta(minutes=1):
        raise HTTPException(422, "Select a date in the past.")
    tomorrow = start.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    if not (start < end <= min(tomorrow, now + timedelta(minutes=1))):
        raise HTTPException(422, "Select one UTC chart day.")

    advisory = await advisory_score_names(project_id) if metric == "failures" else []
    rows = await investigations.groups(project_id, start, end, metric, advisory, offset)
    if len(rows) > investigations.MAX_GROUPS:
        raise HTTPException(422, "Too many distinct groups. Select a smaller time window.")

    # Look up only referenced labels. Never resolve a foreign version ID supplied by a span.
    owners = {r["owner_id"] for r in rows if r["owner_id"]}
    ids = {r["item"] for r in rows if r["dimension"] == "version" and r["item"]}
    agents = dict((await session.execute(
        select(Agent.id, Agent.slug).where(Agent.project_id == project_id, Agent.id.in_(owners))
    )).all()) if owners else {}
    versions = {}
    if ids and agents:
        found = await session.scalars(select(AgentVersion).where(
            AgentVersion.agent_id.in_(agents), AgentVersion.id.in_(ids)
        ))
        versions = {(v.agent_id, v.id): v.label or v.config_hash for v in found}
    return {"project_id": project_id, **compare(metric, rows, agents, versions)}
