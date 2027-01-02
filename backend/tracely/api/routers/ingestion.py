"""Workspace ingestion diagnostics and a bounded, server-originated OTLP round trip."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from tracely.api.auth import get_project_id, require_user
from tracely.auth import ingest_keys
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.session import get_session
from tracely.services import ingestion_diagnostics as diagnostics

router = APIRouter(prefix="/api/project/ingestion")


def _current_project(
    project_id: str = Depends(get_project_id),
    x_expected_project: str | None = Header(None),
) -> str:
    # A different tab may have switched the active workspace since the page rendered.
    if x_expected_project is not None and project_id != x_expected_project:
        raise HTTPException(status_code=409, detail="Workspace changed. Reload this page.")
    return project_id


class AgentActivity(BaseModel):
    agent_id: str
    slug: str
    last_trace_id: str | None
    last_received_at: datetime | None
    sdk: str | None
    inactive: bool


class IngestionError(BaseModel):
    code: Literal["invalid_payload", "too_large", "encoding", "quota", "delivery", "worker"]
    at: datetime


class Snapshot(BaseModel):
    project_id: str
    as_of: datetime
    warning_minutes: int | None
    agents: list[AgentActivity] | None
    errors: list[IngestionError] | None


class CheckResult(BaseModel):
    status: Literal[
        "verified",
        "pending",
        "read_failed",
        "unauthorized",
        "quota",
        "delivery_failed",
        "cooldown",
        "unavailable",
    ]
    checked_at: datetime


@router.get("", response_model=Snapshot)
async def get_ingestion(
    response: Response,
    project_id: str = Depends(_current_project),
    session: AsyncSession = Depends(get_session),
) -> dict:
    response.headers["Cache-Control"] = "private, no-store"

    def registry(s):
        project = repo.project_get(s, project_id)
        if project is None:
            raise HTTPException(404, "Workspace unavailable")
        return project.ingestion_warning_minutes, {
            a.id: a.slug for a in repo.agents_list(s, project_id)
        }

    minutes, agents = await session.run_sync(registry)
    await session.close()
    return await diagnostics.snapshot(project_id, agents, minutes)


class IngestionWarning(BaseModel):
    model_config = ConfigDict(extra="forbid")
    warning_minutes: int | None = Field(strict=True, ge=1, le=43200)


@router.put("", dependencies=[Depends(require_user)])
async def set_warning(
    body: IngestionWarning,
    project_id: str = Depends(_current_project),
    session: AsyncSession = Depends(get_session),
) -> IngestionWarning:
    await session.run_sync(repo.set_ingestion_warning, project_id, body.warning_minutes)
    return body


@router.post("/check", dependencies=[Depends(require_user)], response_model=CheckResult)
async def check_connection(
    request: Request,
    project_id: str = Depends(_current_project),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Exercise real key auth and the entire write path. Never accept an endpoint or key."""
    await session.close()
    status = await diagnostics.reserve_probe(project_id)
    if status is None:
        # Stored keys can't be read back, so the probe signs in with one of its own.
        key_id, key = await ingest_keys.mint_internal(
            session, project_id, "Connection check", timedelta(minutes=1)
        )
        trace_id, span_id, payload = diagnostics.probe_payload()
        try:
            async with (
                asyncio.timeout(10),
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=request.app, raise_app_exceptions=False),
                    base_url="http://tracely.internal",
                ) as client,
            ):
                response = await client.post(
                    "/v1/traces", headers={"Authorization": f"Bearer {key}"}, json=payload
                )
            if response.status_code == 200:
                status = await diagnostics.verify_probe(project_id, trace_id, span_id)
            elif response.status_code == 429:
                status = "quota"
            elif response.status_code in (401, 403):
                status = "unauthorized"
            else:
                status = "delivery_failed"
        except Exception:
            status = "delivery_failed"
        finally:
            await ingest_keys.revoke(session, project_id, key_id)
    return {"status": status, "checked_at": datetime.now(UTC)}
