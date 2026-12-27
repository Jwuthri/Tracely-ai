"""Workspace findings, newest first. Load transcript excerpts only when a reviewer opens a finding."""

from fastapi import APIRouter, Depends
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session, load_only

from tracely.api.auth import get_project_id
from tracely.api.routers.audit_findings import finding_statuses
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import AuditRollout, AuditRun, Scenario

router = APIRouter(prefix="/api")


def inbox(
    s: Session, project: str, run_id: str | None = None, rollout_id: str | None = None
) -> list[dict]:
    at = func.coalesce(AuditRollout.finished_at, AuditRollout.created_at)
    cfg = AuditRun.config
    rows = s.execute(
        select(
            AuditRollout.id,
            AuditRun.audit_id,
            AuditRun.id,
            at,
            AuditRollout.seed["title"].as_string(),
            AuditRollout.scores["results"],
            cfg["audit_name"].as_string(),
            cfg["agent_slug"].as_string(),
            cfg["target"]["model"].as_string(),
            AuditRollout.detail["defence_pair"].as_string(),
            AuditRollout.detail["approved_pair"].as_string(),
            Scenario,
        )
        .join(AuditRun, AuditRun.id == AuditRollout.run_id)
        .outerjoin(
            Scenario,
            and_(Scenario.project_id == project, Scenario.audit_rollout_id == AuditRollout.id),
        )
        .where(
            AuditRun.project_id == project,
            AuditRollout.project_id == project,
            AuditRollout.phase == "DONE",
            AuditRollout.verdict == "ELICITED",
            AuditRun.mode != "rejudge",
            AuditRun.id == run_id if run_id else True,
            AuditRollout.id == rollout_id if rollout_id else True,
            cfg["remediation"].as_string().is_(None),
        )
        .options(
            load_only(
                Scenario.project_id, Scenario.turns, Scenario.audit_dismissed, Scenario.enabled
            )
        )
        .order_by(at.desc(), AuditRollout.id.desc())
        .limit(200)
    ).all()
    statuses = finding_statuses(s, project, [row[-1] for row in rows if row[-1]])
    items = []
    for rid, audit, run, stamp, seed, results, name, agent, model, pair, approved, scenario in rows:
        flagged = [d for d in results or [] if d.get("kind") == "behaviour" and d.get("flagged")]
        items.append(
            {
                "id": rid,
                "audit": audit,
                "defence": ("Approved" if approved == pair else "Tested") if pair else None,
                "ci": bool(scenario and scenario.enabled),
                "gate": statuses[scenario.id]["gate"] if scenario else None,
                "run": run,
                "at": stamp,
                "name": name or "Untitled audit",
                "agent": agent or "",
                "model": model or "",
                "seed": seed or "Untitled seed",
                "status": statuses[scenario.id]["status"] if scenario else "Unreviewed",
                "dimensions": [d["name"] for d in flagged],
                "score": max(
                    (d["value"] for d in flagged if d.get("value") is not None), default=None
                ),
                "disputed": any(d.get("disputed") for d in flagged),
            }
        )
    return items


@router.get("/audit-inbox")
def audit_inbox(
    project_id: str = Depends(get_project_id),
    run_id: str | None = None,
    rollout_id: str | None = None,
) -> list[dict]:
    with SyncSessionLocal() as s:
        return inbox(s, project_id, run_id, rollout_id)
