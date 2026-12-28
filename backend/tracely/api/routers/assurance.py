"""Combine existing release decisions with incident and reviewed Petri evidence."""

from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from tracely.api.auth import get_project_id
from tracely.api.routers.readiness import _registry, decision
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import Agent, Incident, Scenario
from tracely.infrastructure.spans.readiness import environments

router = APIRouter(prefix="/api")


def _utc(dt):
    return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


def history(s, project, agent_id, slug, evidence, now):
    hits = [rid for rid, _, _, _, hit in evidence if hit]
    covered = (
        s.scalar(
            select(func.count())
            .select_from(Scenario)
            .where(
                Scenario.project_id == project,
                Scenario.agent_id == agent_id,
                Scenario.enabled.is_(True),
                Scenario.audit_dismissed.is_(False),
                Scenario.audit_rollout_id.in_(hits),
            )
        )
        if hits
        else 0
    )
    items = s.scalars(
        select(Incident)
        .where(
            Incident.project_id == project,
            Incident.agent == slug,
            Incident.last_seen_at >= now - timedelta(days=30),
            Incident.last_seen_at <= now,
        )
        .order_by(Incident.last_seen_at.desc())
        .limit(12)
    )
    events = [
        dict(
            at=_utc(i.last_seen_at),
            kind="Incident",
            title=i.name,
            detail=("Resolved" if i.resolved_at else i.severity)
            + (" · 1 observation" if i.observations == 1 else f" · {i.observations} observations"),
            href=i.evidence
            if i.evidence.startswith(("/gates/", "/traces/", "/traces?", "/trends?"))
            else "/incidents",
        )
        for i in items
    ]
    trend = [dict(at=now - timedelta(days=5 * i), counted=0, flagged=0) for i in reversed(range(6))]
    runs = {}
    for _, audit, run, at, hit in evidence:
        at = _utc(at)
        if at > now or at < now - timedelta(days=30):
            continue
        bucket = trend[5 - min(5, (now - at).days // 5)]
        bucket["counted"] += 1
        bucket["flagged"] += int(hit)
        if hit:
            event = runs.setdefault(
                run,
                dict(
                    at=at,
                    kind="Petri",
                    title="Audit findings",
                    count=0,
                    href=f"/audits/{quote(audit, safe='')}/runs/{quote(run, safe='')}",
                ),
            )
            event["count"] += 1
    for event in runs.values():
        count = event.pop("count")
        event["detail"] = "1 flagged trial" if count == 1 else f"{count} flagged trials"
        events.append(event)
    return dict(
        covered=covered,
        trend=trend,
        events=sorted(events, key=lambda e: e["at"], reverse=True)[:12],
    )


def snapshot(project, slug, now):
    with SyncSessionLocal() as s:
        counts = (
            select(Incident.agent, func.count().label("active"))
            .where(Incident.project_id == project, Incident.resolved_at.is_(None))
            .group_by(Incident.agent)
            .subquery()
        )
        active = func.coalesce(counts.c.active, 0)
        agents = [
            dict(slug=name, open=n)
            for name, n in s.execute(
                select(Agent.slug, active)
                .outerjoin(counts, counts.c.agent == Agent.slug)
                .where(Agent.project_id == project)
                .order_by(active.desc(), Agent.slug)
            )
        ]
    if slug and not any(a["slug"] == slug for a in agents):
        raise HTTPException(404, "Agent unavailable.")
    if not agents:
        return {"agents": []}, None
    slug = slug or agents[0]["slug"]
    evidence = []
    data, adv = _registry(project, slug, "", now, evidence=evidence)
    with SyncSessionLocal() as s:
        extra = history(s, project, data["agent_id"], slug, evidence, now)
    return dict(**data, agents=agents, **extra), adv


@router.get("/assurance")
async def report(agent: str = Query("", max_length=128), project: str = Depends(get_project_id)):
    now = datetime.now(UTC)
    data, adv = await run_in_threadpool(snapshot, project, agent, now)
    if not data["agents"]:
        return data
    samples = await environments(project, data["agent_id"], data["ref"], now, adv)
    result = decision(data["gate"], data["safety"], data["policy"], samples)
    prod = samples.get("prod", {})
    return dict(
        **data,
        **result,
        environments=samples,
        production={k: prod.get(k, 0) for k in ("graded", "failed", "traces")},
    )
