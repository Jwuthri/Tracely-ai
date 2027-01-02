"""Create, list and revoke ingest keys. A key's value appears once, in the response to its
creation: only its digest is stored."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from tracely.api.auth import require_role, require_user
from tracely.api.user_actions import note
from tracely.auth import Principal, ingest_keys
from tracely.infrastructure.db.models import IngestKey
from tracely.infrastructure.db.session import get_session

router = APIRouter(prefix="/api/ingest-keys")


async def require_key_manager(
    principal: Principal = Depends(require_role("OWNER", "ADMIN")),
) -> Principal:
    """In dev mode an ingest key acts as OWNER. It still must not mint or revoke keys: a person
    does, and dev mode has none."""
    if not principal.user_id:
        raise HTTPException(403, "Sign in to manage ingest keys. Dev mode uses the local dev key.")
    return principal


class NewIngestKey(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)


def public(key: IngestKey) -> dict:
    return {
        "id": key.id,
        "name": key.name,
        "prefix": key.prefix,
        "created_at": key.created_at,
        "last_used_at": key.last_used_at,
    }


@router.get("")
async def listing(
    user: Principal = Depends(require_user), session: AsyncSession = Depends(get_session)
) -> list[dict]:
    return [public(k) for k in await ingest_keys.listing(session, user.project_id)]


@router.post("")
async def create(
    body: NewIngestKey,
    user: Principal = Depends(require_key_manager),
    session: AsyncSession = Depends(get_session),
) -> dict:
    row, raw = ingest_keys.build(user.project_id, body.name)
    result = {**public(row), "key": raw}
    session.add(row)
    await session.commit()
    note(target=body.name, prefix=result["prefix"])
    return result


@router.delete("/{key_id}")
async def revoke(
    key_id: str,
    user: Principal = Depends(require_key_manager),
    session: AsyncSession = Depends(get_session),
) -> dict:
    row = await ingest_keys.revoke(session, user.project_id, key_id)
    if row is None:
        raise HTTPException(404, "ingest key not found")
    note(target=row.name or row.prefix, prefix=row.prefix)
    return {"revoked": True}
