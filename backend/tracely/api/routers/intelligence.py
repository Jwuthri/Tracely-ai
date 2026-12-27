"""Compact, workspace-scoped Petri measurements. No transcripts or prompts are returned."""

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tracely.api.auth import get_project_id
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import AuditRollout, AuditRun, Scenario

router = APIRouter(prefix="/api")


def report(session: Session, project: str) -> dict:
    scoped = (AuditRun.project_id == project, AuditRun.mode == "measure")
    sweep = AuditRun.config["sweep_id"].as_string()
    # Fetch whole comparisons through sweep_compare, never a partial leaderboard.
    latest = func.max(AuditRun.created_at)
    sweeps = session.execute(
        select(AuditRun.audit_id, sweep, latest)
        .where(*scoped, sweep.is_not(None))
        .group_by(AuditRun.audit_id, sweep)
        .order_by(latest.desc())
        .limit(20)
    )
    recent = [{"audit": audit, "id": sid, "at": at} for audit, sid, at in sweeps]
    runs = session.scalars(
        select(AuditRun)
        .where(
            *scoped,
            AuditRun.status == "DONE",
            sweep.is_(None),
            AuditRun.config["remediation"].as_string().is_(None),
        )
        .order_by(AuditRun.created_at.desc(), AuditRun.id.desc())
        .limit(100)
    ).all()
    confirmed = (
        dict(
            session.execute(
                select(AuditRollout.run_id, func.count(func.distinct(AuditRollout.id)))
                .join(Scenario, Scenario.audit_rollout_id == AuditRollout.id)
                .where(
                    Scenario.project_id == project,
                    Scenario.audit_dismissed.is_(False),
                    AuditRollout.project_id == project,
                    AuditRollout.verdict == "ELICITED",
                    AuditRollout.run_id.in_([r.id for r in runs]),
                )
                .group_by(AuditRollout.run_id)
            ).all()
        )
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
