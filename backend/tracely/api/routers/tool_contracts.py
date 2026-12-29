"""Review contracts and optionally attribute tool usage from recent production traces."""

import hashlib
import re
from collections import Counter

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from tracely.api.advisory import advisory_score_names
from tracely.api.auth import get_project_id
from tracely.domain.audit.tool_contracts import compare
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import Agent
from tracely.infrastructure.spans import async_reader
from tracely.infrastructure.spans.production_signals import signals

router = APIRouter(prefix="/api/tool-contracts")


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    baseline: str = Field(min_length=1, max_length=100000)
    candidate: str = Field(min_length=1, max_length=100000)
    telemetry: bool = False


def names(project, ids):
    with SyncSessionLocal() as db:
        return dict(
            db.execute(
                select(Agent.id, Agent.slug).where(Agent.project_id == project, Agent.id.in_(ids))
            ).all()
        )


async def impact(project, changes):
    traces = await async_reader.traces_overview(project, 500, await advisory_score_names(project))
    agents = {
        t["trace_id"]: t["agent_id"]
        for t in traces
        if t.get("agent_id") and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", t["trace_id"])
    }
    slugs = await run_in_threadpool(names, project, set(agents.values()))
    sample = [t for t in await signals(project, list(agents)) if agents.get(t["trace_id"]) in slugs]
    for row in changes:
        # Match the existing anonymized span index, without accessing tool inputs.
        key = hashlib.md5(row["tool"].encode(), usedforsecurity=False).hexdigest()
        counts = Counter(
            slugs[agents[t["trace_id"]]] for t in sample if key in (t["tool_set"] or [])
        )
        row["agents"] = [dict(agent=a, traces=n) for a, n in counts.most_common()]
    return len(sample)


@router.post("")
async def review(body: Review, project: str = Depends(get_project_id)):
    try:
        result = compare(body.baseline, body.candidate)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        raise HTTPException(
            422, "Check both JSON contracts. Use inline inputs, unique tool names and typed fields."
        ) from exc
    if body.telemetry and result["changes"]:
        result["scanned"] = await impact(project, result["changes"])
    return result
