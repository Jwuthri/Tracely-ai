"""Custom dashboards and the metrics query behind them.

Reading is open to an ingest key, so a script can ask the question a chart asks. Saving or deleting
a dashboard changes what the whole workspace sees and needs a signed-in user."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from tracely.api.auth import get_principal, get_project_id, require_user
from tracely.api.user_actions import note
from tracely.api.trend_window import bounds
from tracely.auth import Principal
from tracely.domain.metrics import MAX_DAYS, STARTER, STARTER_ID, DashboardConfig, MetricQuery
from tracely.infrastructure.db import dashboards as db
from tracely.infrastructure.db.session import get_session
from tracely.infrastructure.spans.metrics import QUERY_TIMEOUT_S, MetricsTooSlow
from tracely.services import metrics_service

router = APIRouter(prefix="/api")
MAX_DASHBOARDS = 50


class MetricsRequest(MetricQuery):
    days: int = Field(default=14, ge=1, le=MAX_DAYS, description="A rolling range. Ignored with start and end.")
    start: datetime | None = None
    end: datetime | None = None


@router.post("/metrics/query")
async def query_metrics(
    body: MetricsRequest,
    project_id: str = Depends(get_project_id),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Count, rate, sum or percentile of traces, spans, grades, tokens or cost. Optionally by time and by
    up to two dimensions. A trace belongs to the time it started."""
    now = datetime.now(UTC)
    window = bounds(body.start, body.end).get("window") or (now - timedelta(days=body.days), now)
    try:
        return await metrics_service.answer(session, project_id, body, window)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    except MetricsTooSlow:
        raise HTTPException(
            504, f"This query took longer than {QUERY_TIMEOUT_S} seconds. Choose a shorter range or add a filter."
        ) from None


def _name(value: str) -> str:
    value = value.strip()
    if not value or not value.isprintable():
        raise ValueError("Enter a name.")
    return value


class NewDashboard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, Field(max_length=100), AfterValidator(_name)]
    config: DashboardConfig


class SavedDashboard(NewDashboard):
    revision: int = Field(ge=1, description="The revision this edit started from.")


def _may_delete(row: db.Dashboard, caller: Principal) -> bool:
    return caller.role in ("OWNER", "ADMIN") or bool(caller.user_id and caller.user_id == row.author)


def _view(row: db.Dashboard, caller: Principal) -> dict:
    return {"id": row.id, "name": row.name, "config": row.config, "revision": row.revision,
            "updated_at": row.updated_at, "can_delete": _may_delete(row, caller)}


def _stored(config: DashboardConfig) -> dict:
    return config.model_dump(mode="json", exclude_none=True)


def _same_workspace(caller: Principal, expected: str | None) -> None:
    if expected is not None and expected != caller.project_id:
        raise HTTPException(409, "Workspace changed. Reload this page.")


@router.get("/dashboards")
async def list_dashboards(
    caller: Principal = Depends(get_principal), session: AsyncSession = Depends(get_session)
) -> dict:
    """The built-in starter first, then the workspace's own, oldest first."""
    starter = {"id": STARTER_ID, "name": "Starter", "config": _stored(STARTER), "revision": 0,
               "updated_at": None, "can_delete": False}
    rows = await db.for_project(session, caller.project_id)
    return {"project_id": caller.project_id, "can_edit": caller.role is not None,
            "dashboards": [starter, *(_view(r, caller) for r in rows)]}


@router.post("/dashboards", status_code=201)
async def create_dashboard(
    body: NewDashboard, x_expected_project: str | None = Header(default=None),
    caller: Principal = Depends(require_user), session: AsyncSession = Depends(get_session),
) -> dict:
    _same_workspace(caller, x_expected_project)
    if await db.count(session, caller.project_id) >= MAX_DASHBOARDS:
        raise HTTPException(422, f"A workspace can have {MAX_DASHBOARDS} dashboards. Delete one first.")
    row = db.Dashboard(id=str(uuid4()), project_id=caller.project_id, name=body.name,
                       config=_stored(body.config), revision=1, author=caller.user_id)
    session.add(row)
    await session.commit()
    note(body.name)
    return _view(row, caller)


@router.put("/dashboards/{dashboard_id}")
async def save_dashboard(
    dashboard_id: str, body: SavedDashboard, x_expected_project: str | None = Header(default=None),
    caller: Principal = Depends(require_user), session: AsyncSession = Depends(get_session),
) -> dict:
    _same_workspace(caller, x_expected_project)
    row = await db.locked(session, caller.project_id, dashboard_id)
    if row is None:
        raise HTTPException(404, "Dashboard no longer available")
    if row.revision != body.revision:
        raise HTTPException(409, "Someone else changed this dashboard. Reload it before saving.")
    row.name, row.config, row.revision = body.name, _stored(body.config), row.revision + 1
    await session.commit()
    note(body.name)
    return _view(row, caller)


@router.delete("/dashboards/{dashboard_id}")
async def delete_dashboard(
    dashboard_id: str, x_expected_project: str | None = Header(default=None),
    caller: Principal = Depends(require_user), session: AsyncSession = Depends(get_session),
) -> dict:
    _same_workspace(caller, x_expected_project)
    row = await db.locked(session, caller.project_id, dashboard_id)
    if row is None:
        raise HTTPException(404, "Dashboard no longer available")
    if not _may_delete(row, caller):
        raise HTTPException(403, "Only the author or an admin can delete this dashboard.")
    note(row.name)
    await session.delete(row)
    await session.commit()
    return {"deleted": dashboard_id}
