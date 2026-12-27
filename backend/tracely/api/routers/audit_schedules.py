"""Only workspace owners/admins can approve automatic spending."""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from tracely.api.auth import require_role, require_user
from tracely.auth import Principal
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import Audit, AuditSchedule
from tracely.services.audit_schedules import Plan, configure

router = APIRouter(prefix="/api")
_admin = require_role("OWNER", "ADMIN")
_path = "/audits/{audit_id}/schedule"


def _summary(row: AuditSchedule | None, now: datetime) -> dict:
    state = (row.state if row else {}) or {}
    return {
        "enabled": bool(row and row.enabled),
        "policy": row.policy if row else None,
        "reserved": state.get("reserved", 0) if state.get("month") == now.strftime("%Y-%m") else 0,
        "next": state.get("next"),
        "notice": state.get("notice") or "",
    }


@router.get("/audit-schedules")
def schedules(principal: Principal = Depends(require_user)):
    """List approved and paused schedules without exposing approval or version history."""
    now = datetime.now(UTC)
    with SyncSessionLocal() as s:
        rows = s.scalars(
            select(AuditSchedule)
            .join(Audit, Audit.id == AuditSchedule.audit_id)
            .where(Audit.project_id == principal.project_id)
            .order_by(AuditSchedule.audit_id)
        )
        return [{"audit_id": row.audit_id, **_summary(row, now)} for row in rows]


def _access(audit_id: str, principal: Principal, action="read", plan: Plan | None = None):
    now = datetime.now(UTC)
    with SyncSessionLocal() as s:
        stmt = select(Audit).where(Audit.id == audit_id, Audit.project_id == principal.project_id)
        editing = action != "read"
        audit = s.scalar(stmt.with_for_update() if editing else stmt)
        if not audit:
            raise HTTPException(404, "Audit not found")
        row = s.get(AuditSchedule, audit_id, with_for_update=editing)
        if plan:
            if not row:
                row = AuditSchedule(audit_id=audit_id)
                s.add(row)
            try:
                with s.no_autoflush:
                    configure(s, audit, row, plan, now, principal.user_id or "dev")
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
        elif row and action == "pause":
            row.enabled = False
        data = {
            **_summary(row, now),
            "can_edit": principal.role in ("OWNER", "ADMIN"),
            "last": (row.state or {}).get("last") if row else None,
        }
        if editing:
            s.commit()
        return data


@router.get(_path)
def schedule(audit_id: str, principal: Principal = Depends(require_user)):
    return _access(audit_id, principal)


@router.put(_path)
def approve(audit_id: str, plan: Plan, principal: Principal = Depends(_admin)):
    return _access(audit_id, principal, "save", plan)


@router.delete(_path)
def pause(audit_id: str, principal: Principal = Depends(_admin)):
    return _access(audit_id, principal, "pause")
