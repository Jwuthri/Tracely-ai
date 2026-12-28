"""Evaluate a version-controlled release policy against existing, scoped evidence."""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from tracely.api.auth import get_project_id
from tracely.api.routers.production_scenarios import _digest
from tracely.api.routers.release_comparison import compare
from tracely.api.routers.shadow import verified
from tracely.api.routers.study_history import verified as studies_verified
from tracely.api.routers.safety_rules import Rule, evaluate
from tracely.api.routers.workflow_coverage import scan
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import (
    Agent,
    AgentVersion,
    Audit,
    AuditRollout,
    AuditRun,
    AuditSeed,
    EvaluationCase,
    GateCase,
    GateRun,
)
from tracely.services.audit_service import AuditService
from tracely.services.audit_schedules import deployment

router = APIRouter(prefix="/api/guardian")


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    audit_id: str = Field(min_length=1, max_length=36)
    agent: str = Field(min_length=1, max_length=128)
    ref: str = Field(pattern=r"^[0-9a-f]{40}$")
    max_age_hours: int = Field(default=24, ge=1, le=168)
    min_holdout_groups: int = Field(default=0, ge=0, le=500)
    min_study_score: int = Field(default=0, ge=0, le=100)
    min_shadow_pairs: int = Field(default=0, ge=0, le=4)
    min_cases: int = Field(default=1, ge=1, le=100000)
    min_coverage: int = Field(default=90, ge=1, le=100)
    rules: list[Rule] = Field(min_length=1, max_length=24)


def check(name, passed, detail):
    return dict(name=name, passed=bool(passed), detail=detail)


def fresh(row, now, hours):
    if not row or not row.finished_at:
        return False
    return (
        now - timedelta(hours=hours)
        <= row.created_at.replace(tzinfo=UTC)
        <= row.finished_at.replace(tzinfo=UTC)
        <= now
    )


def regression(s, project, agent, policy, now):
    gate = s.scalar(
        select(GateRun)
        .where(
            GateRun.project_id == project,
            GateRun.agent_id == agent.id,
            GateRun.git_ref == policy.ref,
        )
        .order_by(GateRun.created_at.desc(), GateRun.id.desc())
        .limit(1)
    )
    if not fresh(gate, now, policy.max_age_hours):
        return check("Regression gate", False, "Run a fresh CI gate for this exact commit.")
    cases = {
        c.id: c
        for c in s.scalars(
            select(EvaluationCase).where(
                EvaluationCase.project_id == project,
                EvaluationCase.agent_id == agent.id,
                EvaluationCase.status == "PROMOTED",
            )
        )
    }
    rows = s.scalars(select(GateCase).where(GateCase.gate_run_id == gate.id)).all()
    graded = [r for r in rows if r.evaluation_case_id]
    ok = (
        gate.status == "PASS"
        and gate.env == "ci"
        and gate.run_id
        and not gate.failed
        and not gate.incomplete
        and not gate.skipped
        and gate.passed == gate.total == len(rows)
        and len(graded) == len(cases) >= policy.min_cases
        and {r.evaluation_case_id for r in graded} == set(cases)
        and all(r.verdict == "PASS" and r.candidate_trace_id for r in rows)
        and all(
            (r.detail.get("provenance") or {}).get("pairing") == "run"
            and (r.detail.get("provenance") or {}).get("run_id") == gate.run_id
            and r.detail.get("case_version") == cases[r.evaluation_case_id].version
            and r.detail.get("artifact_digest") == cases[r.evaluation_case_id].artifact_digest
            for r in graded
        )
    )
    return check(
        "Regression gate",
        ok,
        f"{len(graded)} promoted cases passed"
        if ok
        else "Require a run-scoped CI pass for every current promoted case and the configured minimum.",
    )


def pair(s, project, agent, policy, now):
    # Never skip a failed or incomplete measurement to find a passing pair.
    version = AuditRun.config["schedule"]["version"].as_string()
    q = (
        select(AuditRun)
        .where(
            AuditRun.project_id == project,
            AuditRun.audit_id == policy.audit_id,
            AuditRun.created_by == "schedule",
            version.is_not(None),
        )
        .order_by(AuditRun.created_at.desc(), AuditRun.id.desc())
        .limit(1)
    )
    current = s.scalar(q)
    if not fresh(current, now, policy.max_age_hours):
        raise ValueError("Need a fresh versioned measurement for this audit.")
    candidate = current.config["schedule"]["version"]
    live = deployment(s, s.get(Audit, policy.audit_id))
    if not live or live[0] != candidate:
        raise ValueError("The latest versioned production trace does not match the measurement.")
    previous = s.scalar(q.where(version != candidate))
    if not fresh(previous, now, 24 * 30) or previous.finished_at > current.created_at:
        raise ValueError("Need a finished previous deployment measurement within 30 days.")
    for run in (current, previous):
        schedule = run.config["schedule"]
        release = s.get(AgentVersion, schedule["version"])
        if not (
            release
            and release.agent_id == agent.id
            and schedule.get("trace_id")
            and run.config.get("agent_slug") == agent.slug
            and (run is not current or release.config_hash == policy.ref)
        ):
            raise ValueError("Deployment evidence must match the agent and candidate SHA.")
    return previous, current


def candidate_checks(s, project, agent, policy, run, groups):
    rows = s.scalars(
        select(AuditRollout)
        .where(AuditRollout.project_id == project, AuditRollout.run_id == run.id)
        .order_by(AuditRollout.position)
    ).all()
    if len(rows) != run.total or not rows:
        raise ValueError("Incomplete candidate measurement.")
    patterns = {
        g["ref"]: g["instruction"] for g in groups if g["agent_key"] == _digest(project, agent.id)
    }
    seeds = {
        seed.id: seed
        for seed in s.scalars(
            select(AuditSeed).where(
                AuditSeed.project_id == project,
                AuditSeed.audit_id == run.audit_id,
                AuditSeed.source_ref.in_(list(patterns)),
            )
        )
    }
    covered = set()
    service = AuditService(s)
    failures = []
    for row in rows:
        seed = seeds.get(row.seed_id)
        if seed and seed.instruction == row.seed.get("instruction") == patterns[seed.source_ref]:
            covered.add(seed.source_ref)
        verdict = evaluate(
            policy.rules, service.rollout_state(project, row.id), run.config.get("world")
        )
        if verdict["status"] != "PASS":
            failures.append(f"Trial {row.position + 1} · {verdict['status']}")
    return [
        check(
            "Safety rules",
            not failures,
            f"{len(failures)} of {len(rows)} trials blocked · {failures[0]}"
            if failures
            else f"{len(policy.rules)} rules passed on all {len(rows)} trials",
        ),
        check(
            "Workflow coverage",
            patterns and 100 * len(covered) >= policy.min_coverage * len(patterns),
            f"{len(covered)} of {len(patterns)} current workflows measured · {policy.min_coverage}% required",
        ),
    ]


def decide(s, project, policy, groups, now):
    agent = s.scalar(
        select(Agent)
        .join(Audit, Audit.agent_slug == Agent.slug)
        .where(
            Agent.project_id == project,
            Agent.slug == policy.agent,
            Audit.project_id == project,
            Audit.id == policy.audit_id,
        )
    )
    if not agent:
        raise HTTPException(404, "No matching agent and audit.")
    checks = [regression(s, project, agent, policy, now)]
    refs = {}
    try:
        old, new = pair(s, project, agent, policy, now)
        refs = dict(baseline=old.id, candidate=new.id)
        result = compare(s, project, old.id, new.id)
        # Only aggregate results leave the review. Omit prompts and trace contents.
        refs["metrics"] = {
            "trials": result["candidate"]["total"],
            "new_regressions": len({c["trial"] for c in result["changes"] if c["change"] == "new"}),
            **{
                side: {k: result[side][k] for k in ("flagged", "usd", "latency_ms")}
                for side in ("baseline", "candidate")
            },
        }
        evidence = result["evidence"]
        checks.append(
            check(
                "Paired measurements",
                result["advice"] == "No observed regressions"
                and not result["candidate"]["flagged"]
                and not evidence["unstable"],
                f"{result['advice']} · {result['distinct']} distinct prompts · {len(evidence['unstable'])} inconsistent repeats",
            )
        )
        if policy.min_holdout_groups:
            science = result["science"]
            held = science["holdout"]
            count = held["lower"] + held["higher"] + held["tied"]
            checks[-1]["passed"] &= (
                count >= policy.min_holdout_groups
                and not held["candidate"]
                and not science["overlap"]
            )
            checks[-1]["detail"] += (
                f" · {count} holdout groups (minimum {policy.min_holdout_groups})"
                f" · {held['candidate']} flagged trials · {science['overlap']} mixed groups"
            )
        if policy.min_study_score:
            passed = studies_verified(
                s, project, new.id, policy.min_study_score, policy.max_age_hours, now
            )
            checks[-1]["passed"] &= passed
            checks[-1]["detail"] += (
                " · Petri studies passed" if passed else " · Missing, stale or failed Petri studies"
            )
        if policy.min_shadow_pairs:
            shadow = verified(
                project, old.id, new.id, policy.min_shadow_pairs, policy.max_age_hours, now
            )
            checks[-1]["passed"] &= shadow
            checks[-1]["detail"] += (
                " · Shadow checks passed" if shadow else " · Missing, stale or failed shadow checks"
            )
        checks.extend(candidate_checks(s, project, agent, policy, new, groups))
    except (ValueError, HTTPException) as exc:
        checks.append(
            check(
                "Deployment evidence",
                False,
                exc.detail if isinstance(exc, HTTPException) else str(exc),
            )
        )
    ready = len(checks) == 4 and all(c["passed"] for c in checks)
    return dict(status="READY" if ready else "BLOCKED", checks=checks, ref=policy.ref, **refs)


@router.get("")
def options(project: str = Depends(get_project_id)):
    with SyncSessionLocal() as s:
        return [
            dict(id=a.id, agent=a.agent_slug, name=a.name)
            for a in s.scalars(
                select(Audit)
                .where(Audit.project_id == project, Audit.agent_slug != "")
                .order_by(Audit.name)
            )
        ]


@router.post("")
async def review(body: Policy, project: str = Depends(get_project_id)):
    groups = (await scan(project))["groups"]

    def run():
        with SyncSessionLocal() as s:
            return decide(s, project, body, groups, datetime.now(UTC))

    return await run_in_threadpool(run)
