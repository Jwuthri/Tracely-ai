"""Persist simulation settings, closed-vocabulary workloads and aggregate metrics."""

from collections import Counter
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError
from starlette.concurrency import run_in_threadpool

from tracely.api.auth import require_role
from tracely.auth import Principal
from tracely.domain.twin_calibration import compare, summarize
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import Agent
from tracely.infrastructure.db.twins import Twin
from tracely.infrastructure.spans import async_reader
from tracely.infrastructure.spans.production_signals import signals

router = APIRouter(prefix="/api/agent-twins")
operator = require_role("OWNER", "ADMIN")


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Variant(Strict):
    tier: Literal["Standard", "Compact", "Premium"]
    policy: Literal["Immediate", "Verify first"]
    memory: Literal["First", "Latest"]
    write: bool


class Plan(Strict):
    agent: str = Field(min_length=1, max_length=128)
    revision: int = Field(ge=0)
    refresh: bool
    variants: list[Variant] = Field(min_length=3, max_length=3)
    stress: bool
    load: Literal["normal", "spike", "outage"] = "normal"


def lookup(project, agent):
    with SyncSessionLocal() as s:
        aid = s.scalar(select(Agent.id).where(Agent.project_id == project, Agent.slug == agent))
        if not aid:
            raise HTTPException(404, "Select a registered agent.")
        return aid


def current(s, project, aid):
    return s.scalar(select(Twin).where(Twin.project_id == project, Twin.agent_id == aid))


@router.get("")
def read(agent: str = Query(min_length=1, max_length=128), caller: Principal = Depends(operator)):
    project = caller.project_id
    aid = lookup(project, agent)
    with SyncSessionLocal() as s:
        twin = current(s, project, aid)
        return dict(agent=agent, revision=twin.revision, **twin.data) if twin else None


async def capture(project, aid):
    rows = await async_reader.traces_overview(project, 500)
    ids = list(dict.fromkeys(r["trace_id"] for r in rows if r["agent_id"] == aid))
    observed = await signals(project, ids, timing=True)
    eligible = []
    histogram = Counter()
    for row in observed:
        if row["trace_id"] not in ids or row["versions"] > 1:
            continue
        if row.get("started"):
            started = row["started"]
            started = started if started.tzinfo else started.replace(tzinfo=UTC)
            if started > datetime.now(UTC):
                continue
        eligible.append(row)
        kind = next(
            (
                label
                for flag, label in (
                    ("refund", "Refund"),
                    ("booking", "Booking"),
                    ("orders", "Order"),
                )
                if row[flag]
            ),
            "Inquiry",
        )
        histogram[kind, min(5, int(row["tools"])), bool(row["failed"] or row["error"])] += 1
    if not histogram:
        raise HTTPException(
            409, "No eligible production traces in the latest 500. Check the selected agent."
        )
    profile = [
        dict(kind=k, tools=t, fault=f, count=n) for (k, t, f), n in sorted(histogram.items())
    ]
    return profile, eligible


def save(project, aid, body, captured):
    conflict = "Twin changed since it was opened. Reload before saving."
    with SyncSessionLocal() as s:
        twin = current(s, project, aid)
        if (twin.revision if twin else 0) != body.revision:
            raise HTTPException(409, conflict)
        if not twin:
            if not captured:
                raise HTTPException(409, "Capture production patterns first.")
            twin = Twin(id=str(uuid4()), project_id=project, agent_id=aid, data={})
            s.add(twin)
        data = dict(
            twin.data,
            variants=[v.model_dump() for v in body.variants],
            stress=body.stress,
            load=body.load,
        )
        if captured:
            profile, rows = captured
            now = datetime.now(UTC)
            data.update(
                profile=profile,
                captured=now.isoformat(),
                calibration=summarize(rows),
                comparison=compare(twin.data, rows, now),
            )
        twin.data = data
        try:
            s.flush()
            result = dict(agent=body.agent, revision=twin.revision, **data)
            s.commit()
        except (IntegrityError, StaleDataError) as exc:
            raise HTTPException(409, conflict) from exc
        return result


@router.post("")
async def update(body: Plan, caller: Principal = Depends(operator)):
    project = caller.project_id
    aid = await run_in_threadpool(lookup, project, body.agent)
    captured = await capture(project, aid) if body.refresh else None
    return await run_in_threadpool(save, project, aid, body, captured)
