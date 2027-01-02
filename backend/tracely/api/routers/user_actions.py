"""Read the log of user actions. There is no route that edits or deletes an entry."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from tracely.api.auth import require_role
from tracely.auth import Principal
from tracely.infrastructure.db import user_actions as store
from tracely.infrastructure.db.session import get_session

router = APIRouter(prefix="/api")


@router.get("/user-actions")
async def list_user_actions(
    area: str | None = Query(None, max_length=64),
    search: str | None = Query(None, max_length=200),
    since: datetime | None = None,
    until: datetime | None = None,
    before: int | None = Query(None, ge=1, description="`next` from the previous page"),
    limit: int = Query(50, ge=1, le=200),
    principal: Principal = Depends(require_role("OWNER", "ADMIN")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Everything recorded in the caller's organization, across its workspaces, newest first."""
    if not principal.user_id or not principal.organization_id:
        raise HTTPException(403, "Sign in as an owner or admin to read the activity log.")
    org = principal.organization_id
    rows = await store.page(
        session,
        org,
        area=area,
        search=search,
        since=since,
        until=until,
        before=before,
        limit=limit + 1,
    )
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "retention_days": store.RETENTION_DAYS,
        "areas": await store.areas(session, org),
        "next": rows[-1][0].id if more else None,
        "items": [
            {
                "id": r.id,
                "at": r.at,
                "actor": r.actor,
                "actor_id": r.actor_id,
                "actor_kind": r.actor_kind,
                "area": r.area,
                "action": r.action,
                "target": r.target,
                "detail": r.detail,
                "project_id": r.project_id,
                "workspace": workspace,
            }
            for r, workspace in rows
        ],
    }
