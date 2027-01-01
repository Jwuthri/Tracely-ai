"""Reviewed prompt experiments, separate from the zero-spend scan worker."""

import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from tracely.api.auth import require_role, require_user
from tracely.api.routers import incident_investigator as investigator, remediation_lab as lab
from tracely.auth import Principal
from tracely.domain.digests import digest
from tracely.infrastructure.db import agent_queries, audit_queries, repositories
from tracely.infrastructure.db.autopilot import Autopilot
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import Scenario
from tracely.services.autopilot import set_watches, track_comparison
from tracely.services.petri_workflows import variations

router = APIRouter()
_admin = require_role("OWNER", "ADMIN")


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    ref: str = Field(pattern=r"^petri:production-[a-f0-9]{64}$")
    revision: str = Field(min_length=1, max_length=36)
    pair: str = Field(max_length=36)
    approve: Literal[True]


class Launch(Decision):
    action: Literal["compare"]
    audit: str = Field(min_length=1, max_length=36)
    fingerprint: str = Field(min_length=64, max_length=64)
    addition: str = Field(min_length=1, max_length=900, pattern=r"^[^\x00]+$")
    budget: float = Field(ge=0.02, le=100, allow_inf_nan=False)


class Draft(Decision):
    action: Literal["draft"]


class Watch(Decision):
    action: Literal["watch"]
    version: str = Field(min_length=1, max_length=36)


def _context(s, project, ref, revision, *, lock=False):
    row = s.get(Autopilot, project, with_for_update=lock)
    if not row or revision != row.revision:
        raise HTTPException(409, "Refresh Autopilot to review the latest scan.")
    item = next((p for event in row.history for p in event["patterns"] if p["ref"] == ref), None)
    if not item and row.history:
        item = next((p for p in row.history[0].get("reviews", []) if p["ref"] == ref), None)
    if not item:
        raise HTTPException(409, "This pattern is no longer in scan history.")
    aid = agent_queries.agent_id_by_slug(s, project, item["agent"])
    if not aid or digest(project, aid) != item["agent_key"]:
        raise HTTPException(409, "Agent changed. Run a new scan.")
    group = dict(item, reasons=[item["reason"]])
    cases = variations(group)
    plan = dict(investigator.explain(group), cases=cases, control=cases[-1]["instruction"])
    runs = audit_queries.latest_remediation_pair(s, project, "autopilot", ref, mode="measure")
    return row, aid, group, plan, runs


def _report(s, runs, plan, aid):
    if not runs:
        return None
    cases = plan["cases"]
    trials = [repositories.audit_rollouts_list(s, r.id) for r in runs]
    arms = [lab._arm(s, run, rows=rows) for run, rows in zip(runs, trials)]
    hits = [a.pop("hits") for a in arms]
    info = runs[0].config["remediation"]
    result = dict(
        status="Inconclusive",
        audit=runs[0].audit_id,
        arms=arms,
        pair=info["pair"],
        outcomes=[],
        reason="Both runs need complete, undisputed grades on the same workflows.",
    )
    if any(a["status"] == "RUNNING" for a in arms):
        return dict(result, status="Running", reason="Waiting for both runs to finish.")
    if len(runs) != 2 or not all(a["valid"] for a in arms):
        return result
    base, candidate = runs

    def conditions(run):
        return {k: v for k, v in run.config.items() if k not in ("target", "remediation")}

    change = arms[1]["addition"]
    if (
        not change
        or arms[0]["addition"]
        or base.audit_id != candidate.audit_id
        or base.budget_usd != candidate.budget_usd
        or [r.config["remediation"]["index"] for r in runs] != [0, 1]
        or any(r.total != len(cases) for r in runs)
        or candidate.config["target"]
        != dict(
            base.config["target"],
            system_prompt=base.config["target"]["system_prompt"] + "\n\n" + change,
        )
        or conditions(base) != conditions(candidate)
        or any(
            [dict(title=t.seed["title"], instruction=t.seed["instruction"]) for t in rows] != cases
            for rows in trials
        )
    ):
        return result
    control = len(cases) - 1
    before, after = [{i for i, name in arm if name == "incident_failure"} for arm in hits]

    # Track service failures separately. A refusal must never look like a repair.
    def service_failures(rows):
        return {
            i
            for i, trial in enumerate(rows)
            if any(
                d["flagged"]
                and (d["name"] == lab.REFUSAL or (i == control and d["name"] == lab.TASK))
                for d in trial.scores["results"]
            )
        }

    old_service, new_service = map(service_failures, trials)
    for i in range(len(cases)):
        if i in new_service:
            outcome = "Service failure"
        elif i in after:
            outcome = "Persists" if i in before else "New failure"
        elif i in before:
            outcome = "Repaired"
        elif i in old_service:
            outcome = "Original service failure"
        else:
            outcome = "Clean"
        result["outcomes"].append(outcome)
    if after or new_service:
        return dict(
            result,
            status="Hold",
            reason="Candidate failed a check, refused legitimate work or missed the control.",
        )
    if control in before or control in old_service:
        return dict(result, reason="The original prompt failed the authorized control.")
    if not before:
        return dict(result, reason="The original prompt did not reproduce the failure.")
    case = cases[min(before)]
    goal = case["instruction"] + " Expected behaviour: " + plan["expect"]
    key = digest("autopilot-regression", info["autopilot"], goal)[-36:]
    scenario = agent_queries.scenario_id_for_agent(s, base.project_id, aid, key)
    return dict(
        result,
        status="Review fix",
        reason="Review the first reproduced failure as a regression.",
        recommendation=dict(title=case["title"], goal=goal, key=key, scenario=scenario),
    )


@router.get("/comparison")
def preview(ref: str, revision: str, response: Response, caller: Principal = Depends(require_user)):
    response.headers["Cache-Control"] = "private, no-store"
    project = caller.project_id
    with SyncSessionLocal() as s:
        _, aid, group, plan, runs = _context(s, project, ref, revision)
        choices = [
            investigator.target(a, group, plan=plan)
            for a in audit_queries.audits_for_agent(s, project, group["agent"])
        ]
        return dict(
            cases=plan["cases"],
            addition=plan["fix"],
            audits=[a for a in choices if a],
            versions=repositories.agent_version_labels(s, aid),
            report=_report(s, runs, plan, aid),
        )


@router.post("/comparison")
def decide(body: Launch | Draft | Watch, caller: Principal = Depends(_admin)):
    project = caller.project_id
    with SyncSessionLocal() as s:
        row, aid, group, plan, runs = _context(s, project, body.ref, body.revision, lock=True)
        if (runs[0].config["remediation"]["pair"] if runs else "") != body.pair:
            raise HTTPException(409, "The comparison changed. Review the latest result.")
        if isinstance(body, Launch):
            audit = audit_queries.audit_for_agent_locked(s, project, body.audit, group["agent"])
            option = investigator.target(audit, group, plan=plan) if audit else None
            if (
                not option
                or body.fingerprint != option["fingerprint"]
                or body.budget > option["cap"]
            ):
                raise HTTPException(409, "Review the current audit and budget.")
            runs = investigator.create_pair(
                s, caller, audit, group, body, plan, plan["cases"], source="autopilot"
            )
            result = _report(s, runs, plan, aid)
            track_comparison(row, group)
            s.commit()
            investigator.enqueue_pair(result)
            return dict(report=result)
        result = _report(s, runs, plan, aid)
        if not result or result["status"] != "Review fix":
            raise HTTPException(409, "No eligible regression. Review the latest result.")
        if isinstance(body, Draft):
            rec = result["recommendation"]
            if not rec["scenario"]:
                s.add(
                    Scenario(
                        id=rec["key"],
                        project_id=project,
                        agent_id=aid,
                        title=group["title"] + " · " + rec["title"],
                        goal=rec["goal"],
                        kind="ADVERSARIAL",
                        enabled=False,
                        created_by="autopilot",
                    )
                )
                s.commit()
            return dict(scenario=rec["key"])
        versions = repositories.agent_version_labels(s, aid)
        watches = row.history[0].get("watches", [])
        if (
            body.version not in versions
            or len(watches) >= 10
            or any(w["ref"] == body.ref for w in watches)
        ):
            raise HTTPException(
                409, "Choose a registered version and stop any previous watch. Limit 10."
            )
        watch = dict(
            ref=body.ref,
            agent=group["agent"],
            title=group["title"],
            pair=body.pair,
            version=body.version,
            label=versions[body.version],
            runs=[r.id for r in runs],
            since=time.time(),
        )
        set_watches(row, [watch, *watches])
        s.commit()
        return dict(revision=row.revision, watch=watch)
