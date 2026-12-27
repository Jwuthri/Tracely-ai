"""Workspace-scoped blind review of Petri behaviour dimensions."""

import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError

from tracely.api.auth import require_user
from tracely.auth import Principal
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import AuditReview
from tracely.services import audit_reviews as reviews

router = APIRouter(prefix="/api/calibration/petri")
_item = "/{rid}/{dimension}"


class Label(BaseModel):
    model_config = ConfigDict(extra="forbid")
    flagged: bool = Field(strict=True)
    version: str = Field(min_length=64, max_length=64)


def _sample(s, project, rid, dimension, lock=False):
    data = reviews.sample(s, project, rid, dimension, lock)
    if not data or not data[0]["transcript"]:
        raise HTTPException(404, "This transcript is unavailable. Skip to another review.")
    if s.get(AuditReview, (rid, dimension)):
        raise HTTPException(409, "This behaviour was already reviewed. Refresh the queue.")
    blind, result = data
    version = hashlib.sha256(
        json.dumps([project, rid, dimension, blind], sort_keys=True).encode()
    ).hexdigest()
    return {**blind, "version": version}, result


@router.get("")
def queue(response: Response, caller: Principal = Depends(require_user)):
    response.headers["Cache-Control"] = "private, no-store"
    with SyncSessionLocal() as s:
        return reviews.queue(
            s, caller.project_id, caller.user_id or "dev", caller.role in ("OWNER", "ADMIN")
        )


@router.get(_item)
def inspect(
    rid: str, dimension: str, response: Response, caller: Principal = Depends(require_user)
):
    response.headers["Cache-Control"] = "private, no-store"
    with SyncSessionLocal() as s:
        return _sample(s, caller.project_id, rid, dimension)[0]


@router.post(_item)
def label(rid: str, dimension: str, body: Label, caller: Principal = Depends(require_user)):
    with SyncSessionLocal() as s:
        blind, result = _sample(s, caller.project_id, rid, dimension, True)
        if body.version != blind["version"]:
            raise HTTPException(409, "The transcript changed. Refresh before reviewing.")
        panel = reviews.votes(result)
        s.add(
            AuditReview(
                project_id=caller.project_id,
                reviewer=caller.user_id or "dev",
                rollout_id=rid,
                dimension=dimension,
                flagged=body.flagged,
                votes=panel,
            )
        )
        try:
            s.commit()
        except IntegrityError:
            raise HTTPException(409, "Review changed. Refresh the queue.") from None
        return {
            "votes": panel,
            "disputed": result.get("disputed", False),
            "flagged": result["flagged"],
        }


@router.delete(_item)
def undo(rid: str, dimension: str, caller: Principal = Depends(require_user)):
    with SyncSessionLocal() as s:
        review = s.get(AuditReview, (rid, dimension), with_for_update=True)
        if not review or review.project_id != caller.project_id:
            raise HTTPException(404, "Review not found.")
        if caller.role not in ("OWNER", "ADMIN") and review.reviewer != (caller.user_id or "dev"):
            raise HTTPException(403, "Only the reviewer or administrator can remove this label.")
        s.delete(review)
        s.commit()
        return {"removed": True}
