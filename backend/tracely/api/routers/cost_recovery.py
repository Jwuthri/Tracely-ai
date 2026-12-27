"""Admin-only historical pricing. Only an explicit apply may change stored costs."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from tracely.api.auth import require_role
from tracely.api.trend_window import bounds
from tracely.auth import Principal
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.services import cost_recovery

router = APIRouter()
_admin = require_role("OWNER", "ADMIN")


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: datetime
    end: datetime
    action: Literal["preview", "apply"]
    confirmation: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


@router.post("/trends/costs/recovery")
def review(
    body: Review, response: Response, x_expected_project: str = Header(),
    principal: Principal = Depends(_admin),
) -> dict:
    response.headers["Cache-Control"] = "private, no-store"
    if x_expected_project != principal.project_id:
        raise HTTPException(409, "Workspace changed. Reload this page.")
    if (body.action == "apply") != bool(body.confirmation):
        raise HTTPException(422, "Preview before applying prices.")
    start, end = bounds(body.start, body.end)["window"]
    with SyncSessionLocal() as session:
        try:
            return cost_recovery.review(session, principal, start, end, body.confirmation)
        except cost_recovery.StalePreview:
            raise HTTPException(409, "The calls or rates have changed. Preview again.") from None
        except cost_recovery.InvalidRecovery as exc:
            raise HTTPException(422, str(exc)) from None


@router.get("/trends/costs/recovery")
def history(
    response: Response, x_expected_project: str = Header(),
    principal: Principal = Depends(_admin),
) -> list[dict]:
    response.headers["Cache-Control"] = "private, no-store"
    if x_expected_project != principal.project_id:
        raise HTTPException(409, "Workspace changed. Reload this page.")
    with SyncSessionLocal() as session:
        return cost_recovery.history(session, principal.project_id)
