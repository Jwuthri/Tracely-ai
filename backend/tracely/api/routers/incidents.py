"""Signed-in workspace inbox. Ingest credentials cannot read the roster or triage."""

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from tracely.api.auth import require_user
from tracely.auth import Principal
from tracely.infrastructure.db import incidents
from tracely.infrastructure.db.engine import SyncSessionLocal

router = APIRouter()


@router.get("/incidents")
def list_incidents(
    view: Literal["open", "acknowledged", "snoozed", "resolved"] = "open",
    offset: int = Query(default=0, ge=0, le=2_147_483_647),
    limit: int = Query(default=25, ge=1, le=50),
    compact: bool = False,
    principal: Principal = Depends(require_user),
) -> dict:
    with SyncSessionLocal() as s:
        return incidents.inbox(
            s, principal.project_id, datetime.now(UTC), "open" if compact else view,
            offset, limit, compact=compact,
        )


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["acknowledge", "resolve", "severity", "assign", "snooze"]
    value: str = Field(default="", max_length=36)


@router.patch("/incidents/{incident_id}")
def edit_incident(
    incident_id: str,
    body: Action,
    x_expected_project: str = Header(),
    principal: Principal = Depends(require_user),
) -> dict:
    if x_expected_project != principal.project_id:
        raise HTTPException(409, "Workspace changed. Refresh the inbox.")
    with SyncSessionLocal() as s:
        try:
            incidents.triage(
                s, principal.project_id, principal.user_id, incident_id,
                body.action, body.value, datetime.now(UTC),
            )
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        s.commit()
    return {"id": incident_id}
