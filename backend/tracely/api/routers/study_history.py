"""Opt-in version-pinned Petri studies. Only fresh worker results can satisfy Guardian."""

from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from tracely.api.auth import require_role
from tracely.api.routers.petri_studies import Study, compare
from tracely.auth import Principal
from tracely.infrastructure.db import agent_queries, audit_queries, studies
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import (
    AuditRun,
    StudyResult,
    StudySchedule,
)
from tracely.services.study_runs import score, target

router = APIRouter(prefix="/api/study-history")
operator = require_role("OWNER", "ADMIN")
Kind = Literal["chaos", "metamorphic"]


class Schedule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    measurement: str = Field(min_length=1, max_length=36)
    kind: Kind
    days: Literal[1, 7]
    runs: int = Field(ge=1, le=30)
    budget: float = Field(gt=0, le=2, allow_inf_nan=False)
    approve: bool


class Import(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    agent: str = Field(min_length=1, max_length=128)
    version: str = Field(min_length=1, max_length=128)
    evidence: Study


@router.get("")
def history(agent: str, caller: Principal = Depends(operator)):
    project = caller.project_id
    with SyncSessionLocal() as s:
        results = [
            dict(r.data, id=r.id, created=r.created, source=r.source, agent=r.agent)
            for r in studies.results_for_agent(s, project, agent)
        ]
        schedules = [
            dict(id=r.id, due=r.due, remaining=r.remaining, **r.config)
            for r in studies.schedules_for_agent(s, project, agent)
        ]
        options = [
            info
            for r in audit_queries.scheduled_runs_for_agent(s, project, agent)
            if (info := target(s, project, r))
        ]
    return dict(results=results, schedules=schedules, options=options)


@router.post("/import")
def save(body: Import, caller: Principal = Depends(operator)):
    if not body.evidence.answers:
        raise HTTPException(422, "Supply SDK decisions.")
    project = caller.project_id
    report = compare(body.evidence, project)
    with SyncSessionLocal() as s:
        if not agent_queries.agent_id_by_slug(s, project, body.agent):
            raise HTTPException(404, "Agent unavailable.")
        rid = str(uuid4())
        s.add(
            StudyResult(
                id=rid,
                project_id=project,
                agent=body.agent,
                source="sdk",
                measurement="",
                created=datetime.now(UTC),
                data=dict(
                    version=body.version,
                    settings=report["settings"],
                    **score(body.evidence.kind, report["candidate"]),
                ),
            )
        )
        s.commit()
    return dict(id=rid)


@router.post("/schedule")
def schedule(body: Schedule, caller: Principal = Depends(operator)):
    if not body.approve:
        raise HTTPException(422, "Explicit approval required.")
    with SyncSessionLocal() as s:
        info = target(s, caller.project_id, s.get(AuditRun, body.measurement))
        if not info:
            raise HTTPException(404, "Versioned fixed-prompt measurement unavailable.")
        sid = str(uuid4())
        s.add(
            StudySchedule(
                id=sid,
                project_id=caller.project_id,
                measurement=body.measurement,
                due=datetime.now(UTC),
                remaining=body.runs,
                config=dict(**info, kind=body.kind, days=body.days, budget=body.budget),
            )
        )
        s.commit()
    return dict(id=sid)


@router.delete("/{sid}")
def cancel(sid: str, caller: Principal = Depends(operator)):
    with SyncSessionLocal() as s:
        row = s.get(StudySchedule, sid, with_for_update=True)
        if not row or row.project_id != caller.project_id:
            raise HTTPException(404, "Schedule unavailable.")
        row.remaining = 0
        s.commit()
    return dict(cancelled=True)
