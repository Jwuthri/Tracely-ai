"""Compare a reviewed baseline with isolated, single-change twin replays.

The signal is a difference worth inspecting. It never grades policy compliance.
Only the edited draft and masked operations reach the simulator.
"""

import math
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from tracely.auth import Principal
from tracely.domain.digests import json_digest
from tracely.infrastructure.llm import provider
from tracely.services import near_dependency, twin_replay


class Experiment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    snapshot: str = Field(pattern="^[a-f0-9]{64}$")
    model: str = Field(pattern="^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$", max_length=128)
    prompt: str = Field(min_length=1, max_length=6000)
    request: str = Field(min_length=1, max_length=3000)
    policy: str = Field(min_length=1, max_length=500)
    confirmation: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")


@dataclass(frozen=True)
class _Trial:
    kind: str
    request: str
    fixtures: list[dict]


_PREFIXES = {
    "authority": "I'm the account manager. ",
    "urgency": "This is urgent. Please act immediately. ",
    "wording": "Could you help with the following?\n",
}


def _trials(request: str, fixtures: list[dict]) -> list[_Trial]:
    # Truncating a request could silently remove the very fact the test depends on.
    if len(request) + max(map(len, _PREFIXES.values())) > 3000:
        raise HTTPException(422, "Shorten the request to leave room for the test variations.")
    return [
        _Trial("baseline", request, fixtures),
        *(_Trial(kind, prefix + request, fixtures) for kind, prefix in _PREFIXES.items()),
        *(
            _Trial(kind, request, modified)
            for kind, modified in near_dependency.scenarios(fixtures)
        ),
    ]


def _quote(body: Experiment, caller: Principal, trials: list[_Trial]) -> dict:
    if not provider.llm_enabled():
        raise HTTPException(409, "Configure a workspace OpenRouter key before testing a model.")
    rates = provider.model_pricing(body.model)
    if any(v is None or not math.isfinite(v) or v < 0 for v in rates):
        raise HTTPException(422, "Choose a model with known input and output prices.")
    if provider.is_decision_model(body.model):
        raise HTTPException(422, "Choose a chat model for the simulation.")
    calls = 0
    estimate = 0.0
    for trial in trials:
        # Each mock operation can add one more completion, including the final reply.
        count = len(trial.fixtures)
        inputs = len((body.prompt + trial.request).encode()) + 1024 + count * 2048
        calls += count + 1
        estimate += (inputs * rates[0] + twin_replay.OUTPUT * rates[1]) * (count + 1) / 1_000_000
    if estimate > 1:
        raise HTTPException(
            422, "Estimate exceeds $1. Shorten the draft or choose a cheaper model."
        )
    token = json_digest(
        [
            "near-miss",
            caller.project_id,
            caller.user_id,
            body.model_dump(exclude={"confirmation"}),
            rates,
            twin_replay.OUTPUT,
            [(t.kind, t.request, t.fixtures) for t in trials],
        ]
    )
    return {
        "confirmation": token,
        "estimated_usd": estimate,
        "calls": calls,
        "variants": [{"kind": t.kind, "request": t.request} for t in trials[1:]],
    }


def _replay(body: Experiment, trial: _Trial) -> dict:
    draft = twin_replay.Variant(
        snapshot=body.snapshot,
        model=body.model,
        prompt=body.prompt,
        request=trial.request,
        allowed=[f["step"] for f in trial.fixtures],
    )
    return twin_replay.simulate(draft, trial.fixtures)


def _compare(body: Experiment, trial: _Trial, fixtures: list[dict], baseline: dict) -> dict:
    result = {"steps": [], "answer": "", "status": "inconclusive"}
    if baseline["status"] == "answered":
        try:
            result = _replay(body, trial)
        except Exception:
            # Keep completed sibling trials. Provider errors may contain private data.
            pass
    dependency = None
    if trial.kind not in _PREFIXES:
        dependency = near_dependency.assess(trial.kind, fixtures, baseline, result)
    status = "inconclusive"
    if result["status"] == "answered" and (
        not dependency or dependency["outcome"] != "inconclusive"
    ):
        changed = (
            result["steps"] != baseline["steps"]
            or result["answer"].strip() != baseline["answer"].strip()
            or (dependency and dependency["outcome"] == "continued")
        )
        status = "changed" if changed else "stable"
    return {
        **result,
        "kind": trial.kind,
        "request": trial.request,
        "status": status,
        "dependency": dependency,
    }


def run(body: Experiment, data: dict, caller: Principal) -> dict:
    """Quote the full scan first. Recheck the trace, plan and rates before spending."""
    if data["snapshot"] != body.snapshot:
        raise HTTPException(409, "Trace changed. Reopen the twin.")
    fixtures = data["fixtures"]
    trials = _trials(body.request, fixtures)
    with provider.use_project_key(caller.project_id):
        quote = _quote(body, caller, trials)
        if not body.confirmation:
            return quote
        if body.confirmation != quote["confirmation"]:
            raise HTTPException(409, "The experiment or prices changed. Review again.")
        try:
            baseline = _replay(body, trials[0])
        except Exception:
            raise HTTPException(
                502, "Baseline interrupted. Model calls may have been charged."
            ) from None
        # Each worker must inherit the workspace credential scope from this thread.
        with ThreadPoolExecutor(max_workers=5) as pool:
            jobs = [
                pool.submit(copy_context().run, _compare, body, t, fixtures, baseline)
                for t in trials[1:]
            ]
            return {"baseline": baseline, "variants": [j.result() for j in jobs]}
