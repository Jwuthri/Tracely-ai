"""Test single interventions on recorded Petri returns with frozen downstream decisions."""

import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import select

from tracely.api.auth import require_role
from tracely.api.routers.agent_team import (
    TOOLS,
    Choice,
    Desk,
    Experiment,
    Member,
    Strict,
    stream,
)
from tracely.auth import Principal
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import TeamRecording

router = APIRouter(prefix="/api/causes")


class Change(Strict):
    index: int = Field(ge=0, lt=9)
    field: Literal["prompt", "model"]
    value: str = Field(min_length=1, max_length=900)
    budget: float = Field(gt=0, le=2, allow_inf_nan=False)
    approve: bool


class Study(Strict):
    recording: str = Field(min_length=1, max_length=36)
    change: Change | None = None


def replay(run, steps, replace=None, stop=None):
    desk = Desk(run)
    for i, step in enumerate(steps[:stop]):
        if desk.status != "Running":
            break
        if desk.role != step["role"]:
            return None
        choice = Choice.model_validate(step["choice"])
        desk.apply((replace or {}).get(i, choice), True)
    return desk


def outcome(desk):
    if desk is None or desk.status == "Running":
        return {"status": "Unknown", "reason": "Changed route needs new downstream decisions."}
    last = desk.history[-1]
    return {
        "status": desk.status,
        "reason": last["issue"] or f"{last['role']} · {last['choice']['tool']}",
    }


def alternatives(run, steps, control):
    for i, step in enumerate(steps):
        choice = Choice.model_validate(step["choice"])
        role = step["role"]
        options = []
        if choice.amount != run.amount:
            options.append(("Order amount", "amount", run.amount))
        if choice.tool == "handoff" and role in TOOLS and role != "Finance":
            options.append(("Required check", "tool", TOOLS[role]))
        if role in TOOLS and choice.tool == TOOLS[role] and not run.team[role].enabled:
            options.append(("Permission", "enabled", True))
        for name, field, value in options:
            candidate = run.model_copy(deep=True)
            fixes = {}
            if field == "enabled":
                candidate.team[role].enabled = True
            else:
                fixes[i] = choice.model_copy(update={field: value})
            result = outcome(replay(candidate, steps, fixes))
            yield dict(
                name=f"{name} · {role} #{i + 1}",
                detail=f"Set {field} to {value}.",
                advice=f"Review {role} at step {i + 1}. Validate {field} before continuing.",
                pairs=[dict(control=control, test=result)],
            )


def paid(caller, change, run, steps):
    if not change.approve:
        raise HTTPException(422, "Explicit paid replay approval is required.")
    if change.index >= len(steps):
        raise HTTPException(422, "Select a recorded decision.")
    role = steps[change.index]["role"]
    candidate = run.model_copy(deep=True)
    old = run.team[role]
    if getattr(old, change.field) == change.value:
        raise HTTPException(422, "Change one setting before replay.")
    try:
        revised = Member.model_validate({**old.model_dump(), change.field: change.value})
    except ValueError:
        raise HTTPException(422, "Check the model identifier or prompt.") from None
    if any(m.model.startswith("sandbox/") for m in (old, revised)):
        raise HTTPException(422, "Choose a step using a provider model.")
    candidate.team[role] = revised
    spent = 0
    pairs = []
    for _ in range(3):
        pair = {}
        for key, arm in (("control", run), ("test", candidate)):
            arm.budget = change.budget - spent
            desk = replay(arm, steps, stop=change.index)
            # Consume one decision only. The remainder of the path is frozen.
            iterator = stream(desk, caller.project_id)
            try:
                frame = json.loads(next(iterator))
            finally:
                iterator.close()
            if "event" not in frame:
                raise HTTPException(
                    409, "Pair incomplete. " + frame["status"] + " Check usage before retrying."
                )
            spent += frame["reserved"]
            if spent > change.budget:
                raise HTTPException(409, "Budget exceeded. Check usage before retrying.")
            decision = Choice.model_validate(frame["event"]["choice"])
            result = outcome(replay(arm, steps, {change.index: decision}))
            pair[key] = {**result, "action": decision.tool, "message": decision.message}
        pairs.append(pair)
    return dict(
        name=f"{role} {change.field} · #{change.index + 1}",
        detail=f"Changed {change.field} to {change.value}",
        advice=f"Review the {role} {change.field} and validate on fresh conversations.",
        pairs=pairs,
        reserved=spent,
    )


@router.post("")
def compare(body: Study, caller: Principal = Depends(require_role("OWNER", "ADMIN"))):
    with SyncSessionLocal() as session:
        data = session.scalar(
            select(TeamRecording.data).where(
                TeamRecording.id == body.recording, TeamRecording.project_id == caller.project_id
            )
        )
    if not data:
        raise HTTPException(404, "Recording unavailable.")
    if any(step.get("intervention") for step in data["steps"]):
        raise HTTPException(422, "Use Time Travel for paths with checkpoint changes.")
    if data["status"] not in ("Blocked", "Declined"):
        raise HTTPException(422, "Choose a blocked or declined refund.")
    run = Experiment(
        team=data["team"],
        amount=data["amount"],
        request=data["request"],
        approve=body.change is not None,
        budget=body.change.budget if body.change else 1.0,
    )
    steps = data["steps"]
    full = replay(run, steps)
    if full is None or full.status != data["status"] or len(full.history) != len(steps):
        raise HTTPException(409, "Original path no longer matches.")
    control = outcome(full)
    if body.change:
        return paid(caller, body.change, run, steps)
    return dict(control=control, branches=list(alternatives(run, steps, control)))
