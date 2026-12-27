"""Trends & analytics: time-series + roll-ups over traces, failures, gates, and clusters.

Pure HTTP shaping — ClickHouse series live in `infrastructure.clickhouse.async_reader`,
Postgres rollups in `infrastructure.db.repositories`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from tracely.infrastructure.db.models import Project
from starlette.concurrency import run_in_threadpool

from tracely.api import trend_library
from tracely.api.routers import cost_recovery
from tracely.infrastructure import spans
from tracely.api.trend_window import bounds
from tracely.api.advisory import advisory_score_names
from tracely.api.auth import get_principal, get_project_id, require_role
from tracely.auth import Principal
from tracely.infrastructure.db.session import get_session
from tracely.infrastructure.llm import provider
from tracely.infrastructure.spans import efficiency, spending
from tracely.services import spending as costs
from tracely.infrastructure.spans import async_reader
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.engine import SyncSessionLocal

router = APIRouter(prefix="/api")
router.include_router(cost_recovery.router)
router.post("/trends/library")(trend_library.update)


@router.get("/onboarding/milestones")
async def onboarding_milestones(project_id: str = Depends(get_project_id)) -> dict:
    """The workspace's activation milestones — durable, sample-vs-real, with elapsed times."""
    from tracely.services import milestones

    def work():
        with SyncSessionLocal() as s:
            return {"project_id": project_id, "items": milestones.for_project(s, project_id)}

    return await run_in_threadpool(work)


@router.get("/ops")
async def ops(
    days: int = 14, project_id: str = Depends(get_project_id),
    start: datetime | None = None, end: datetime | None = None,
) -> dict:
    """Latency / throughput / cost roll-up (the observability panel on Trends)."""
    return await async_reader.ops_metrics(project_id, max(1, min(days, 90)), **bounds(start, end))


@router.get("/trends")
async def trends(
    days: int = 14, project_id: str = Depends(get_project_id),
    start: datetime | None = None, end: datetime | None = None,
) -> dict:
    days = max(1, min(days, 90))
    span = bounds(start, end)
    advisory = await advisory_score_names(project_id)
    daily = await async_reader.daily_trace_failures(project_id, days, advisory, **span)
    total_traces, total_failures = await async_reader.trace_failure_totals(
        project_id, days, advisory, **span
    )

    def registry():
        with SyncSessionLocal() as s:
            return repo.gate_cluster_trends(s, project_id, days, **span)

    rollups = await run_in_threadpool(registry)
    return {
        "days": days,
        "daily": daily,
        "gates_daily": rollups.pop("gates_daily"),
        "summary": {
            "total_traces": total_traces,
            "total_failures": total_failures,
            "failure_rate": round(total_failures / total_traces, 3) if total_traces else 0.0,
            **rollups,
        },
    }


@router.get("/trends/agents")
async def compare_agents(days: int = 14, project_id: str = Depends(get_project_id)) -> list[dict]:
    """Whole-window metrics for registered agents with traces in this project."""
    days = max(1, min(days, 90))
    advisory = await advisory_score_names(project_id)
    rows = await async_reader.agent_metrics(project_id, days, advisory)

    def registry():
        with SyncSessionLocal() as s:
            return {a.id: a.slug for a in repo.agents_list(s, project_id)}

    names = await run_in_threadpool(registry)
    return [{**r, "slug": names[r["agent_id"]]} for r in rows if r["agent_id"] in names]


@router.get("/trends/versions")
async def versions_with_library(
    days: int = 14, principal: Principal = Depends(get_principal),
    start: datetime | None = None, end: datetime | None = None,
    session: AsyncSession = Depends(get_session),
) -> dict:
    result = await trend_versions(days, principal.project_id, **bounds(start, end))
    if principal.role:
        project = await session.get(Project, principal.project_id)
        if project:
            result["library"] = trend_library.visible(project.trend_library, principal)
    return result


async def trend_versions(days: int, project_id: str, window=None) -> dict:
    """Version registration time is an observation, never a confirmed rollout time."""

    def registry():
        with SyncSessionLocal() as s:
            return repo.recent_agent_versions(s, project_id, max(1, min(days, 90)), window=window)

    rows = await run_in_threadpool(registry)
    return {"project_id": project_id, "versions": rows}


@router.get("/trends/version-metrics")
async def compare_versions(
    agent_id: str, days: int = 14, project_id: str = Depends(get_project_id)
) -> list[dict]:
    """Only versions seen on traces in this window, regardless of registration date."""
    days = max(1, min(days, 90))

    def registry():
        with SyncSessionLocal() as s:
            if not repo.agent_in_project(s, project_id, agent_id):
                return {}, {}
            return repo.agent_version_labels(s, agent_id), repo.recent_gate_candidates(
                s, project_id, agent_id, days
            )

    labels, gates = await run_in_threadpool(registry)
    if not labels:
        return []
    advisory = await advisory_score_names(project_id)
    rows = await async_reader.version_metrics(project_id, agent_id, days, advisory, list(gates))
    result = []
    for row in rows:
        if row["version_id"] not in labels:
            continue
        matches = set(row.pop("candidates") or [])
        gate = next((g for trace_id, g in gates.items() if trace_id in matches), None)
        result.append({**row, "version": labels[row["version_id"]], "gate": gate})
    return result


@router.get("/trends/costs")
async def cost_report(
    response: Response,
    days: int = 14, start: datetime | None = None, end: datetime | None = None,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    response.headers["Cache-Control"] = "private, no-store"
    project_id = principal.project_id
    days = max(1, min(days, 90))
    now = datetime.now(UTC)
    selected = bounds(start, end).get("window")
    month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    def registry(s):
        project = repo.project_get(s, project_id)
        if project is None:
            raise HTTPException(404, "Workspace unavailable")
        names = {a.id: a.slug for a in repo.agents_list(s, project_id)}
        return (project.monthly_budget_cents, names, project.model_rates or {},
                repo.advisory_score_names(s, project_id))

    budget, names, rates, advisory = await session.run_sync(registry)
    await session.close()
    since, until = selected or (now - timedelta(days=days), now)
    app, judges = await spending.usage(project_id, since, month, now, **({"until": until} if selected else {}))
    outcomes = await efficiency.report(project_id, since, until, advisory, names) if app else None

    def price():
        with provider.use_project_key(project_id):
            return costs.summary(now, names, app, judges, budget)

    return {
        "project_id": project_id,
        "can_edit": principal.role in ("OWNER", "ADMIN"),
        "efficiency": outcomes,
        "model_rates": rates if principal.role in ("OWNER", "ADMIN") else {},
        "recovery": {"start": since, "end": until, "can_apply": spans.POSTGRES},
        "elapsed_days": (until - since).total_seconds() / 86400,
        "days": days,
        **await run_in_threadpool(price),
    }


class MonthlyBudget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    budget_cents: int | None = Field(strict=True, gt=0, le=1_000_000_000)


@router.put("/trends/costs/budget", response_model=MonthlyBudget)
async def update_budget(
    body: MonthlyBudget,
    x_expected_project: str = Header(),
    principal: Principal = Depends(require_role("OWNER", "ADMIN")),
    session: AsyncSession = Depends(get_session),
) -> MonthlyBudget:
    if x_expected_project != principal.project_id:
        raise HTTPException(409, "Workspace changed. Reload this page.")
    project = await session.get(Project, principal.project_id, with_for_update=True, populate_existing=True)
    if project is None:
        raise HTTPException(404, "Workspace unavailable")
    if project.monthly_budget_cents != body.budget_cents:
        project.budget_notifications = None
    project.monthly_budget_cents = body.budget_cents
    await session.commit()
    return body


class TokenRates(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input: float = Field(strict=True, gt=0, le=100_000, allow_inf_nan=False)
    output: float = Field(strict=True, gt=0, le=100_000, allow_inf_nan=False)


class ModelPrice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = Field(min_length=1, max_length=256)
    rates: TokenRates | None


@router.put("/trends/costs/price")
async def update_model_price(
    body: ModelPrice,
    x_expected_project: str = Header(),
    principal: Principal = Depends(require_role("OWNER", "ADMIN")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    if x_expected_project != principal.project_id:
        raise HTTPException(409, "Workspace changed. Reload this page.")
    model = body.model.strip()
    if not model or not model.isprintable():
        raise HTTPException(422, "Enter a model ID.")
    project = await session.get(
        Project, principal.project_id, with_for_update=True, populate_existing=True
    )
    if project is None:
        raise HTTPException(404, "Workspace unavailable")
    rates = dict(project.model_rates or {})
    if body.rates is None:
        rates.pop(model, None)
    else:
        if model not in rates and len(rates) >= 200:
            raise HTTPException(422, "At most 200 custom models per workspace.")
        rates[model] = body.rates.model_dump()
    project.model_rates = rates
    await session.commit()
    return {"model_rates": rates}
