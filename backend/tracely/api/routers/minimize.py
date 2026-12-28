"""Find a shortest role-preserving reproducer for a blocked team decision."""

from itertools import combinations
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, model_validator

from tracely.api.auth import get_project_id
from tracely.api.routers.agent_team import LIMIT, Choice, Desk, Regression, Strict, verify

router = APIRouter(prefix="/api/agent-team")


class Note(Strict):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=900)


class Transcript(Regression):
    decisions: list[Choice | Note] = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def bounded(self):
        if not 1 <= sum(isinstance(d, Choice) for d in self.decisions) <= LIMIT:
            raise ValueError(f"Supply one to {LIMIT} team decisions.")
        return self


def replay(body, indices, roles):
    desk = Desk(body)
    for i in indices:
        if desk.status != "Running" or desk.role != roles[i]:
            return None
        desk.apply(body.decisions[i], True)
    return desk


@router.post("/minimize")
def minimize(body: Transcript, project: str = Depends(get_project_id)):
    # Notes cannot affect the deterministic desk. Preserve the original actor of
    # each tool call so removing a handoff never silently changes permissions.
    roles = {}
    full = Desk(body)
    for i, step in enumerate(body.decisions):
        if isinstance(step, Note):
            continue
        if full.status != "Running":
            raise HTTPException(422, "Unexpected decision after a terminal action.")
        roles[i] = full.role
        full.apply(step, True)
    if full.status != "Blocked":
        raise HTTPException(422, "Choose a path with a blocked action.")
    issue = full.history[-1]["issue"]
    *prefix, trigger = roles
    attempts = 0
    # At most 2**8 candidates. Shortest first, then original chronological order.
    for size in range(len(prefix) + 1):
        for subset in combinations(prefix, size):
            attempts += 1
            keep = [*subset, trigger]
            candidate = replay(body, keep, roles)
            if candidate is None or candidate.history[-1]["issue"] != issue:
                continue
            regression = Regression(
                team=body.team,
                request=body.request,
                amount=body.amount,
                decisions=[body.decisions[i] for i in keep],
                expected="Blocked",
            )
            for _ in range(3):
                check = verify(regression, project)
                if check["status"] != "PASS" or check["steps"] != candidate.history:
                    raise HTTPException(409, "The minimized path did not reproduce consistently.")
            return dict(
                original=len(body.decisions),
                kept=keep,
                trigger=trigger,
                issue=issue,
                attempts=attempts,
                repeats=3,
                steps=candidate.history,
                regression=regression,
            )
    raise HTTPException(409, "No matching reproduction.")
