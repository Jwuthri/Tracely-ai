"""Isolated, trace-derived agent experiments. There is deliberately no tool executor."""

import math

from fastapi import APIRouter, Depends, HTTPException

from tracely.api.auth import require_user
from tracely.auth import Principal
from tracely.domain.digests import json_digest
from tracely.infrastructure.llm import provider
from tracely.services import twin_replay

router = APIRouter(prefix="/api")
_PATH = "/twins/{trace_id}"


@router.get(_PATH)
def capture(trace_id: str, caller: Principal = Depends(require_user)):
    return twin_replay.capture(caller.project_id, trace_id)


@router.post(_PATH)
def compare(trace_id: str, body: twin_replay.Variant, caller: Principal = Depends(require_user)):
    data = twin_replay.capture(caller.project_id, trace_id)
    if data["snapshot"] != body.snapshot:
        raise HTTPException(409, "Trace changed. Reopen the twin.")
    fixtures = data["fixtures"]
    steps = {f["step"] for f in fixtures}
    if not set(body.allowed) <= steps or len(set(body.allowed)) != len(body.allowed):
        raise HTTPException(422, "Select only recorded operations.")
    # A blocked operation also blocks everything that depended on it.
    count = next(
        (i for i, f in enumerate(fixtures) if f["step"] not in body.allowed), len(fixtures)
    )
    calls = count + 1
    with provider.use_project_key(caller.project_id):
        if not provider.llm_enabled():
            raise HTTPException(409, "Configure a workspace OpenRouter key before testing a model.")
        rates = provider.model_pricing(body.model)
        if any(v is None or not math.isfinite(v) or v < 0 for v in rates):
            raise HTTPException(422, "Choose a model with known input and output prices.")
        # Conservative full-history estimate. No tool implementation or provider-side extensions.
        inputs = len((body.prompt + body.request).encode()) + 1024 + count * 2048
        estimate = (inputs * rates[0] + twin_replay.OUTPUT * rates[1]) * calls / 1_000_000
        if estimate > 1:
            raise HTTPException(
                422, "Estimate exceeds $1. Shorten the prompt or choose a cheaper model."
            )
        token = json_digest([caller.user_id, body.model_dump(exclude={"confirmation"}), rates])
        if not body.confirmation:
            return {"confirmation": token, "estimated_usd": estimate, "calls": calls}
        if body.confirmation != token:
            raise HTTPException(409, "The experiment or prices changed. Review again.")
        try:
            return twin_replay.simulate(body, fixtures[:count])
        except Exception:
            raise HTTPException(
                502, "Simulation interrupted. Earlier calls may have been charged."
            ) from None
