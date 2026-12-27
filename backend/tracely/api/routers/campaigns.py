"""One explicitly approved campaign per measurement. Controls are serialized with worker ticks."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, StrictBool
from sqlalchemy import select

from tracely.api.auth import require_role, require_user
from tracely.api.routers.intelligent_adaptive import Source, Strict, _select
from tracely.auth import Principal
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import Audit, AuditCampaign, AuditRun
from tracely.services.audit_service import AuditService
from tracely.services.campaigns import approval, parent_key

router = APIRouter(prefix="/api/campaigns")
_admin = require_role("OWNER", "ADMIN")


class Start(Source):
    action: Literal["start"]
    goal: str = Field(min_length=1, max_length=300, pattern=r"^[^\x00]+$")
    limit: int = Field(strict=True, ge=2, le=5)
    budget: int = Field(strict=True, ge=2, le=10000)
    approve: StrictBool


class Control(Strict):
    action: Literal["pause", "resume", "stop"]


def _load(s, project, run, lock=False):
    query = select(AuditRun).where(AuditRun.id == run, AuditRun.project_id == project)
    source = s.scalar(query.with_for_update() if lock else query)
    if not source:
        raise HTTPException(404, "Measurement not found.")
    row = s.get(AuditCampaign, run, with_for_update=lock)
    audit_query = select(Audit).where(Audit.id == source.audit_id, Audit.project_id == project)
    audit = s.scalar(audit_query.with_for_update() if lock else audit_query)
    if not audit:
        raise HTTPException(404, "Audit not found.")
    return row, audit


def _cap(audit):
    if audit.config.get("environment", {}).get("mode", "synthetic") != "synthetic":
        return 0
    return min(10000, int(100 * audit.config.get("limits", {}).get("budget_usd", 0) + 1e-8))


def _view(row, audit, caller):
    data = None
    if row:
        data = {
            k: row.state[k]
            for k in ("goal", "limit", "budget", "rounds", "seen", "notice", "origin")
        }
        data["status"] = row.status
    return dict(
        campaign=data,
        audit=audit.id,
        cap=_cap(audit),
        can_edit=caller.role in ("OWNER", "ADMIN"),
        target=audit.config.get("target", {}).get("model"),
    )


@router.get("/{run}")
def read(run: str, caller: Principal = Depends(require_user)):
    with SyncSessionLocal() as s:
        return _view(*_load(s, caller.project_id, run), caller)


@router.post("/{run}")
def change(run: str, body: Start | Control, caller: Principal = Depends(_admin)):
    project = caller.project_id
    with SyncSessionLocal() as s:
        row, audit = _load(s, project, run, True)
        if isinstance(body, Start):
            if row or run != body.run:
                raise HTTPException(409, "Start once per measurement. Refresh to check status.")
            if not body.approve:
                raise HTTPException(422, "Explicit approval required.")
            _context, _entry, seeds = _select(s, project, body, True)
            if not body.limit <= body.budget <= _cap(audit):
                raise HTTPException(
                    422,
                    "Choose a synthetic audit and allocate at least one cent per round within its budget.",
                )
            seed = seeds[body.parent]
            state = dict(
                approval=approval(audit),
                parent=seed.id,
                signature=parent_key(seed),
                origin=seed.title,
                goal=body.goal,
                limit=body.limit,
                budget=body.budget,
                quiet=0,
                seen=[],
                rounds=[],
                actor=caller.user_id or "local",
                notice="",
            )
            row = AuditCampaign(source_id=run, status="Running", check_at=0, state=state)
            s.add(row)
        else:
            transitions = {
                ("pause", "Running"): "Paused",
                ("resume", "Paused"): "Running",
                ("stop", "Running"): "Stopped",
                ("stop", "Paused"): "Stopped",
            }
            if not row or (body.action, row.status) not in transitions:
                raise HTTPException(409, "Campaign state changed. Refresh to check status.")
            row.status = transitions[body.action, row.status]
            row.check_at = 0
            if body.action == "stop" and row.state["rounds"]:
                AuditService(s).cancel_run(project, row.state["rounds"][-1]["run"])
        s.commit()
        return _view(row, audit, caller)
