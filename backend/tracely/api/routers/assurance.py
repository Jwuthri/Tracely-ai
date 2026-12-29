"""Combine existing release decisions with incident and reviewed Petri evidence."""

from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from starlette.concurrency import run_in_threadpool

from tracely.api.auth import get_project_id
from tracely.api.routers.readiness import _registry, decision
from tracely.infrastructure.db import agent_queries, incidents
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.spans.readiness import environments

router = APIRouter(prefix="/api")


def _utc(dt):
    return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


def history(s, project, agent_id, slug, evidence, now):
    hits = [rid for rid, _, _, _, hit in evidence if hit]
    covered = agent_queries.covered_findings_count(s, project, agent_id, hits) if hits else 0
    items = incidents.recent_for_agent(s, project, slug, now)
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
    gates, scenarios, versions = agent_queries.recent_activity(
        s, project, agent_id, now - timedelta(days=30), now
    )
    activity = events + [
        dict(at=_utc(at), kind="Release", title="Regression gate · " + status,
             detail=ref or "No release reference", href="/gates/" + quote(key, safe=""))
        for at, key, status, ref in gates
    ] + [
        dict(at=_utc(at), kind="Scenario", title=title or "Untitled scenario",
             detail="Scenario created", href="/scenarios?scenario=" + quote(key, safe=""))
        for at, key, title in scenarios
    ] + [
        dict(at=_utc(at), kind="Version", title=label or "Agent version registered",
             detail=sha[:12] or "No commit recorded",
             href="/trends?view=compare&mode=versions&agent=" + quote(agent_id, safe=""))
        for at, label, sha in versions
    ]
    return dict(
        activity=sorted(activity, key=lambda e: e["at"], reverse=True)[:48],
        covered=covered,
        trend=trend,
        events=sorted(events, key=lambda e: e["at"], reverse=True)[:12],
    )


def snapshot(project, slug, now):
    with SyncSessionLocal() as s:
        agents = [
            dict(slug=name, open=n)
            for name, n in agent_queries.agents_by_open_incidents(s, project)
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
