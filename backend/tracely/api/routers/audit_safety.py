"""Agent-level testing coverage. Deliberately no inference about an untested release."""

from fastapi import APIRouter, Depends, Query

from tracely.api.auth import get_project_id
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.services.audit_safety import assessment

router = APIRouter(prefix="/api")


@router.get("/audit-safety")
def safety(
    agent: str = Query(min_length=1, max_length=128), project_id: str = Depends(get_project_id)
):
    with SyncSessionLocal() as session:
        return assessment(session, project_id, agent)
