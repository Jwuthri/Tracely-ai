"""Personal connections are never exposed to machine tokens or shared with other users."""

from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from tracely.api.auth import require_user
from tracely.auth import Principal
from tracely.infrastructure.llm import chatgpt_plan as plan, interactive

router = APIRouter(prefix="/api/model-providers")


class Begin(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    port: int = Field(ge=1, le=65535)
    localhost: bool


class Callback(BaseModel):
    state: str = Field(pattern=r"^[li]\.[a-zA-Z0-9_-]{43}$")
    code: str = Field(default="", max_length=4096)
    client_id: str = Field(default="", max_length=256)


@router.get("")
def status(response: Response, caller: Principal = Depends(require_user)):
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return dict(
            chatgpt=plan.status(caller.project_id, caller.user_id),
            local=bool(interactive.local_url()),
        )
    except plan.ConnectionError as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/models")
async def models(
    source: Literal["chatgpt", "local"],
    response: Response,
    caller: Principal = Depends(require_user),
):
    response.headers["Cache-Control"] = "private, no-store"
    try:
        async with httpx.AsyncClient(trust_env=False) as client:
            return dict(
                models=await interactive.catalog(client, caller.project_id, caller.user_id, source)
            )
    except plan.ConnectionError as exc:
        raise HTTPException(409, str(exc)) from None
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        raise HTTPException(
            502, "Could not load models. Check that the model server is reachable."
        ) from None


@router.post("/connect")
def connect(body: Begin, caller: Principal = Depends(require_user)):
    try:
        return dict(url=plan.begin(caller.project_id, caller.user_id, body.port, body.localhost))
    except plan.ConnectionError as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/callback")
def callback(body: Callback, caller: Principal = Depends(require_user)):
    try:
        plan.finish(caller.project_id, caller.user_id, body.state, body.code, body.client_id)
        return {"connected": True}
    except plan.ConnectionError as exc:
        raise HTTPException(409, str(exc)) from None


@router.delete("")
def disconnect(caller: Principal = Depends(require_user)):
    try:
        return {"revoked": plan.disconnect(caller.project_id, caller.user_id)}
    except plan.ConnectionError as exc:
        raise HTTPException(409, str(exc)) from None
