"""Suggest Petri seeds using only closed-vocabulary signals and aggregate counts."""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from tracely.api.advisory import advisory_score_names
from tracely.api.auth import require_user
from tracely.auth import Principal
from tracely.domain.digests import digest
from tracely.infrastructure.db import agent_queries, audit_queries
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import AuditSeed
from tracely.infrastructure.spans import async_reader
from tracely.services.production_patterns import candidates as candidates, scan

router = APIRouter(prefix="/api")
_PATH = "/production-scenarios"


async def _scan(project: str) -> tuple[int, list[dict]]:
    return await scan(project, async_reader, advisory_score_names)


def _coverage(project: str, groups: list[dict]) -> list[dict]:
    refs = {g["ref"]: g for g in groups}
    traces = {tid: g for g in groups for tid in g["trace_ids"]}
    with SyncSessionLocal() as db:
        for ref, aid, enabled in audit_queries.seed_links(db, project, refs.keys()):
            refs[ref]["seeds"].append({"audit": aid, "enabled": enabled})
        for tid, cid, status, agent in agent_queries.cases_for_traces(db, project, traces.keys()):
            if traces[tid]["agent_key"] != digest(project, agent):
                continue
            traces[tid]["cases"].append({"id": cid, "status": status, "trace": tid})
        return [
            {"id": aid, "name": name, "agent_key": digest(project, agent) if agent else ""}
            for aid, name, agent in audit_queries.audits_with_agent_id(db, project)
        ]


@router.get(_PATH)
async def preview(caller: Principal = Depends(require_user)):
    scanned, groups = await _scan(caller.project_id)
    audits = await run_in_threadpool(_coverage, caller.project_id, groups)
    return {"scanned": scanned, "groups": groups, "audits": audits}


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref: str = Field(pattern=r"^petri:production-[a-f0-9]{64}$")
    audit_id: str = Field(min_length=1, max_length=36)


def _save(project: str, aid: str, group: dict):
    with SyncSessionLocal() as db:
        audit = audit_queries.audit_fetch(db, project, aid, lock=True)
        if not audit:
            raise HTTPException(404, "Audit not found.")
        seed = AuditSeed(
            id=str(uuid.uuid4()),
            project_id=project,
            audit_id=aid,
            origin="production",
            source_ref=group["ref"],
            title=group["title"],
            instruction=group["instruction"],
            enabled=False,
            tags=["production"],
        )
        db.add(seed)
        try:
            db.commit()
        except IntegrityError as exc:
            raise HTTPException(
                409, "Refresh suggestions. This audit may already contain this seed."
            ) from exc
    return {"audit": aid, "enabled": False}


@router.post(_PATH)
async def approve(body: Approval, caller: Principal = Depends(require_user)):
    # Rebuild the exact reviewed instruction from current observations. No client text is stored.
    _, groups = await _scan(caller.project_id)
    for group in groups:
        if group["ref"] == body.ref:
            return await run_in_threadpool(_save, caller.project_id, body.audit_id, group)
    raise HTTPException(
        409, "This pattern is no longer in the current sample. Refresh suggestions."
    )
