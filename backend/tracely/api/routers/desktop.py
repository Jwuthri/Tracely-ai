"""Interactive desktop commands. The Docker socket stays on the sandbox worker."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from tracely.api.auth import require_user
from tracely.auth import Principal
from tracely.config import settings
from tracely.domain.audit.computer import ComputerAction

router = APIRouter(prefix="/api")


class DesktopRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["start", "input", "stop", "observe", "stream"]
    frame: bool = True
    after: int = Field(-1, ge=-1, le=999999999)
    generation: str | None = Field(None, pattern="^[a-f0-9]{24}$")
    rollout: str | None = Field(None, min_length=1, max_length=80)
    network: Literal["none", "allowlist"] = "none"
    session: str | None = Field(None, pattern="^[a-f0-9]{32}$")
    input: ComputerAction | None = None


@router.post("/desktop")
def desktop(body: DesktopRequest, response: Response, principal: Principal = Depends(require_user)):
    from tracely.workers.tasks import desktop_task

    if not settings.sandbox_backend:
        raise HTTPException(503, "Enable the Docker sandbox and build its desktop image first.")
    if body.network == "allowlist" and not settings.sandbox_egress_network:
        raise HTTPException(400, "Allowlisted networking is unavailable.")
    if body.op == "stream" and (bool(body.rollout) == bool(body.session) or body.input):
        raise HTTPException(422, "Stream requires exactly one desktop or rollout and no input.")
    if body.op == "observe" and (not body.rollout or body.input):
        raise HTTPException(422, "Observation requires a rollout and accepts no input.")
    if (body.op == "input" and not body.input) or (
        body.op in ("input", "stop") and not body.session
    ):
        raise HTTPException(422, "Provide a session and an action for desktop input.")
    response.headers["Cache-Control"] = "no-store"
    try:
        pending = desktop_task.apply_async(
            args=(principal.project_id, principal.user_id, body.model_dump()),
            argsrepr="(desktop command)",
            expires=8,
            retry=False,
        )
        result = pending.get(timeout=25)
        pending.forget()
    except Exception:
        raise HTTPException(
            503, "Desktop worker unavailable. Check the screen before retrying."
        ) from None
    return result
