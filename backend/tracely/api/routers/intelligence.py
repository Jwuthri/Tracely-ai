"""Compact, workspace-scoped Petri measurements. No transcripts or prompts are returned."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from tracely.api.auth import get_project_id
from tracely.infrastructure.db import audit_queries
from tracely.infrastructure.db.engine import SyncSessionLocal

router = APIRouter(prefix="/api")


def report(session: Session, project: str) -> dict:
    # Fetch whole comparisons through sweep_compare, never a partial leaderboard.
    sweeps = audit_queries.recent_sweeps(session, project)
    recent = [{"audit": audit, "id": sid, "at": at} for audit, sid, at in sweeps]
    runs = audit_queries.recent_headline_runs(session, project).all()
    confirmed = (
        dict(audit_queries.confirmed_findings_by_run(session, project, [r.id for r in runs]).all())
        if runs
        else {}
    )
    items = []
    for run in runs:
        cfg, summary = run.config, run.summary or {}
        verdicts = summary.get("verdicts") or {}
        items.append(
            {
                "id": run.id,
                "audit": run.audit_id,
                "at": run.created_at,
                "agent": cfg.get("agent_slug") or "",
                "model": (cfg.get("target") or {}).get("model", ""),
                "status": summary.get("status"),
                "interval": summary.get("rate_ci_clustered"),
                "elicited": verdicts.get("ELICITED", 0),
                "counted": summary.get("counted", 0),
                "total": run.total,
                "spend": run.spend_usd,
                "confirmed": confirmed.get(run.id, 0),
                "dimensions": [
                    {"name": name, "flagged": d["flagged"], "n": d["n"]}
                    for name, d in (summary.get("dimensions") or {}).items()
                    if d.get("kind") == "behaviour" and d.get("n") and "flagged" in d
                ],
            }
        )
    return {"runs": items, "sweeps": recent}


@router.get("/audit-demo")
def audit_demo(project_id: str = Depends(get_project_id)) -> dict:
    """Synthetic walkthrough only. This endpoint never reads or writes workspace data."""
    from tracely.services.audit_demo import preview

    return preview()


@router.get("/audit-intelligence")
def intelligence(project_id: str = Depends(get_project_id)) -> dict:
    with SyncSessionLocal() as session:
        return report(session, project_id)
