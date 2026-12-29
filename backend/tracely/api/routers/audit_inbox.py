"""Workspace findings, newest first. Load transcript excerpts only when a reviewer opens a finding."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from tracely.api.auth import get_project_id
from tracely.api.routers.audit_findings import finding_statuses
from tracely.infrastructure.db import audit_queries
from tracely.infrastructure.db.engine import SyncSessionLocal

router = APIRouter(prefix="/api")


def inbox(
    s: Session, project: str, run_id: str | None = None, rollout_id: str | None = None
) -> list[dict]:
    rows = audit_queries.finding_rows(s, project, run_id, rollout_id).all()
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
