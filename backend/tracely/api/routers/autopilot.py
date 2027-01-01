"""Review recurring production patterns without making any provider calls."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from tracely.api.auth import require_role, require_user
from tracely.api.routers import autopilot_comparison
from tracely.auth import Principal
from tracely.services import autopilot

router = APIRouter(prefix="/api/autopilot")
router.include_router(autopilot_comparison.router)
_admin = require_role("OWNER", "ADMIN")


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["scan", "enable", "pause", "approve", "confirm", "withdraw", "stop"]
    revision: str = Field(max_length=36)
    budget: int = Field(default=3, ge=1, le=10)
    ref: str = Field(default="", pattern=r"^petri:production-[a-f0-9]{64}$")
    confirm: Literal[True]


@router.get("")
def preview(response: Response, caller: Principal = Depends(require_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return dict(**autopilot.read(caller.project_id), admin=caller.role in ("OWNER", "ADMIN"))


@router.post("")
async def change(body: Request, caller: Principal = Depends(_admin)):
    project = caller.project_id
    kwargs = {}
    if body.action == "scan":
        kwargs.update(sample=await autopilot.scan(project), budget=body.budget)
    elif body.action in ("approve", "confirm", "withdraw", "stop"):
        if not body.ref:
            raise HTTPException(422, "Choose a pattern.")
        if body.action == "stop":
            kwargs.update(stop=body.ref)
        elif body.action == "approve":
            kwargs.update(approve=body.ref)
        else:
            kwargs.update(feedback=(body.ref, body.action == "confirm"))
    else:
        kwargs.update(enabled=body.action == "enable", budget=body.budget)
    try:
        data = await run_in_threadpool(autopilot.save, project, body.revision, **kwargs)
    except autopilot.Stale:
        raise HTTPException(409, "The scan changed. Refresh before acting.") from None
    return dict(**data, admin=True)
