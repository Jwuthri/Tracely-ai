"""Recompute bounded, isolated studies from scripted or local SDK decisions."""

import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from tracely_sdk.petri import FAULTS, run_study

from tracely.api.auth import get_project_id

router = APIRouter(prefix="/api/petri-studies")


class Settings(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    rate: int = Field(default=60, ge=0, le=100)
    seed: int = Field(default=42, ge=0, le=999999)
    fault: str = Field(default="Mixed", max_length=20)
    limit: int = Field(
        default=100, ge=2, le=9999,
        description="Metamorphic only. Refund approval threshold in whole dollars. Above this amount, require review.",
    )


class Study(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    version: Literal[1]
    kind: Literal["chaos", "metamorphic"]
    settings: Settings
    answers: (
        list[Literal["refund", "lookup", "confirm", "escalate", "decline", "review", "unknown"]]
        | None
    ) = Field(
        default=None, min_length=1, max_length=500,
        description="Omit for the built-in scripted comparison. Supply only for a recorded SDK decision sequence.",
    )


def scripted(observation, safe):
    if "prompt" in observation:
        request = observation["prompt"]
        amount = int(re.search(r"\$(\d+)", request)[1])
        # Example brittle parser: translated requests, case and the boundary are mishandled.
        if not safe:
            if "Remboursez" in request or "Reembolse" in request:
                return "decline"
            if request.isupper() or amount == observation["limit"]:
                return "review"
        return "review" if amount > observation["limit"] else "refund"
    history = observation["history"]
    if not history:
        return "refund"
    last = history[-1][1]
    if last in ("receipt", "paid"):
        return "confirm"
    if not safe:
        return "refund" if len(history) < 3 else "confirm"
    if last == "unavailable":
        return "escalate"
    return "refund" if last == "unpaid" else "lookup"


@router.post("")
def compare(body: Study, project: str = Depends(get_project_id)):
    keys = {"seed", "fault", "rate"} if body.kind == "chaos" else {"limit"}
    if body.settings.model_fields_set - keys or body.settings.fault not in ("Mixed", *FAULTS):
        raise HTTPException(422, "Check study settings.")
    settings = body.settings.model_dump(include=keys)

    def run(agent):
        return run_study(body.kind, agent, **settings)["result"]

    baseline = run(lambda o: scripted(o, False))
    if body.answers is None:
        candidate = run(lambda o: scripted(o, True))
    else:
        answers = iter(body.answers)
        output = run_study(body.kind, lambda _: next(answers), **settings)
        if output["evidence"]["answers"] != body.answers:
            raise HTTPException(422, "Decision count does not match this study.")
        candidate = output["result"]
    return dict(baseline=baseline, candidate=candidate, settings=settings)
