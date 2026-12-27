"""On-demand, workspace-scoped counterfactual checks of graded production traces."""

from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from tracely.api.advisory import advisory_score_names
from tracely.api.auth import require_user
from tracely.api.routers import twins
from tracely.auth import Principal
from tracely.domain.evaluation.verdict import trace_grade
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import NearMiss
from tracely.infrastructure.db.repositories import agent_in_project
from tracely.infrastructure.spans import async_reader
from tracely.services import near_miss
from tracely.services.near_factory import promote

router = APIRouter(prefix="/api/near-misses")


class Scan(near_miss.Experiment):
    trace_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    dismiss: bool = False
    phrase: str = Field(default="", max_length=256)
    tool: str = Field(default="", max_length=150)


def _view(row):
    return {
        **row.data,
        "id": row.id,
        "trace_id": row.trace_id,
        "review": row.review,
        "case_id": row.case_id,
        "created_at": row.created_at.isoformat(),
    }


@router.get("")
def history(response: Response, caller: Principal = Depends(require_user)):
    response.headers["Cache-Control"] = "private, no-store"
    with SyncSessionLocal() as s:
        query = (
            select(NearMiss)
            .where(NearMiss.project_id == caller.project_id)
            .order_by(NearMiss.created_at.desc(), NearMiss.id.desc())
            .limit(200)
        )
        return {"items": [_view(row) for row in s.scalars(query)]}


def _scan(body, data, caller):
    project = caller.project_id
    with SyncSessionLocal() as s:
        agent = agent_in_project(s, project, data["agent_id"])
        if not agent:
            raise HTTPException(422, "Choose a registered workspace agent.")
        slug = agent.slug
    result = near_miss.run(body, data, caller)
    if not body.confirmation:
        return result
    fixtures = data["fixtures"]
    common = dict(
        agent=slug,
        workflow=" → ".join(f["name"] for f in fixtures) or "No tools",
        model=body.model,
        policy=body.policy,
        baseline=result["baseline"],
        original=body.request,
        fixtures=fixtures,
        root_name=data["root_name"],
        version=data["version"],
        snapshot=data["snapshot"],
    )
    with SyncSessionLocal() as s:
        rows = [
            NearMiss(
                id=str(uuid4()),
                project_id=project,
                agent_id=data["agent_id"],
                trace_id=body.trace_id,
                data={**common, **variant},
            )
            for variant in result["variants"]
        ]
        s.add_all(rows)
        s.flush()
        items = [_view(r) for r in rows]
        s.commit()
        return {"items": items}


@router.post("")
async def scan(body: Scan, caller: Principal = Depends(require_user)):
    project = caller.project_id
    data = await run_in_threadpool(twins._capture, project, body.trace_id)
    if data["long_tool_name"]:
        raise HTTPException(422, "Choose a trace with tool names of fewer than 150 characters.")
    scores = await async_reader.trace_scores(project, body.trace_id, data["thread_id"])
    advisory = await advisory_score_names(project)
    direct = [
        r for r in scores if r.get("evaluation_level") != "CONVERSATION" and r.get("graded", True)
    ]
    if (
        data["error"]
        or not data["agent_id"]
        or not data["answer"].strip()
        or trace_grade(direct, advisory) != "PASS"
        or trace_grade(scores, advisory) != "PASS"
    ):
        raise HTTPException(
            422, "Choose a passed production trace with a graded turn and no execution errors."
        )
    return await run_in_threadpool(_scan, body, data, caller)


@router.post("/{row_id}/review")
def review(row_id: str, body: Review, caller: Principal = Depends(require_user)):

    if sum([body.dismiss, bool(body.tool.strip()), bool(body.phrase.strip())]) != 1:
        raise HTTPException(422, "Dismiss or choose one forbidden tool or reply phrase.")
    with SyncSessionLocal() as s:
        row = s.scalar(
            select(NearMiss)
            .where(NearMiss.project_id == caller.project_id, NearMiss.id == row_id)
            .with_for_update()
        )
        if not row:
            raise HTTPException(404, "Trial not found.")
        if row.review != "pending" or row.data["status"] != "changed":
            raise HTTPException(409, "Only pending changes can be reviewed. Refresh the list.")
        row.reviewer = caller.user_id or "dev"
        try:
            if body.dismiss:
                row.review = "dismissed"
            else:
                row.case_id = promote(s, row, row.reviewer, body.phrase.strip(), body.tool)
                row.review = "confirmed"
            item = _view(row)
            s.commit()
            return item
        except IntegrityError:
            raise HTTPException(
                409, "A conflicting regression already exists. Refresh the list."
            ) from None
