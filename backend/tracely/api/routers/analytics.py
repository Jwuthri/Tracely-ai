"""Trends & analytics: time-series + roll-ups over traces, failures, gates, and clusters.

Pure HTTP shaping — ClickHouse series live in `infrastructure.clickhouse.async_reader`,
Postgres rollups in `infrastructure.db.repositories`.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from starlette.concurrency import run_in_threadpool

from tracely.api.advisory import advisory_score_names
from tracely.api.auth import get_project_id
from tracely.infrastructure.spans import async_reader
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.engine import SyncSessionLocal

router = APIRouter(prefix="/api")


@router.get("/onboarding/milestones")
async def onboarding_milestones(project_id: str = Depends(get_project_id)) -> dict:
    """The workspace's activation milestones — durable, sample-vs-real, with elapsed times."""
    from tracely.services import milestones

    def work():
        with SyncSessionLocal() as s:
            return {"project_id": project_id, "items": milestones.for_project(s, project_id)}

    return await run_in_threadpool(work)


@router.get("/ops")
async def ops(days: int = 14, project_id: str = Depends(get_project_id)) -> dict:
    """Latency / throughput / cost roll-up (the observability panel on Trends)."""
    return await async_reader.ops_metrics(project_id, max(1, min(days, 90)))


@router.get("/trends")
async def trends(days: int = 14, project_id: str = Depends(get_project_id)) -> dict:
    days = max(1, min(days, 90))
    advisory = await advisory_score_names(project_id)
    daily = await async_reader.daily_trace_failures(project_id, days, advisory)
    total_traces, total_failures = await async_reader.trace_failure_totals(
        project_id, days, advisory
    )

    def registry():
        with SyncSessionLocal() as s:
            return repo.gate_cluster_trends(s, project_id, days)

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
async def trend_versions(days: int = 14, project_id: str = Depends(get_project_id)) -> dict:
    """Version registration time is an observation, never a confirmed rollout time."""

    def registry():
        with SyncSessionLocal() as s:
            return repo.recent_agent_versions(s, project_id, max(1, min(days, 90)))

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
