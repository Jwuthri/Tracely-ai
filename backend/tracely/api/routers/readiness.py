"""Release evidence combines commit-specific checks with an agent-wide audit history."""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from tracely.api.auth import get_principal, require_role
from tracely.auth import Principal
from tracely.api.routers.release_evidence import build_checks
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db import agent_queries
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.spans.readiness import environments
from tracely.services.audit_safety import assessment

router = APIRouter(prefix="/api")
_last_week = timedelta(days=7)


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    min_samples: int = Field(default=20, ge=1, le=100000)
    min_safety: float = Field(default=95, ge=0, le=100)
    max_failure_pp: float = Field(default=2, ge=0, le=100)
    max_latency_pct: float = Field(default=20, ge=0, le=1000)
    max_cost_pct: float = Field(default=20, ge=0, le=1000)


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_id: str
    previous: Policy
    policy: Policy


@router.put("/readiness")
def update(body: Edit, principal: Principal = Depends(require_role("OWNER", "ADMIN"))):
    with SyncSessionLocal() as s:
        a = agent_queries.agent_locked(s, principal.project_id, body.agent_id)
        if not a:
            raise HTTPException(404, "Agent not found in this workspace.")
        if Policy(**(a.release_policy or {})) != body.previous:
            raise HTTPException(409, "Policy changed. Reload before saving.")
        a.release_policy = body.policy.model_dump()
        s.commit()
        return body.policy


def _registry(project, slug, ref, now, *, evidence=None, confidence=False):
    with SyncSessionLocal() as s:
        a = repo.monitor_agent(s, project, slug)
        if not a:
            raise HTTPException(404, "Agent not found.")
        g = agent_queries.latest_gate(s, project, a.id, ref or None)
        gate = None
        if g:
            finished = g.finished_at
            if finished and not finished.tzinfo:
                finished = finished.replace(tzinfo=UTC)
            gate = dict(
                id=g.id,
                ref=g.git_ref,
                status=g.status,
                total=g.total,
                passed=g.passed,
                failed=g.failed,
                skipped=g.skipped,
                incomplete=g.incomplete,
                finished_at=finished,
                fresh=bool(finished and now - _last_week <= finished <= now),
            )
        safety = assessment(s, project, slug, evidence=evidence)
        data = dict(
            agent_id=a.id,
            agent=slug,
            ref=ref or (g.git_ref if g else ""),
            gate=gate,
            policy=Policy(**(a.release_policy or {})),
            safety={
                k: safety[k]
                for k in (
                    "status",
                    "score",
                    "counted",
                    "flagged",
                    "reviewed",
                    "confidence",
                    "latest_at",
                )
            },
        )
        if confidence:
            data["build_checks"], data["audit_run_ids"] = build_checks(
                s, project, a, gate, data["ref"], now
            )
        return data, repo.advisory_score_names(s, project)


def decision(gate, safety, policy, environments, extra=()):
    checks = list(extra)

    def add(name, state, detail, action):
        checks.append(
            dict(name=name, status=state, detail=detail, action=action if state != "PASS" else "")
        )

    missing = "INSUFFICIENT_EVIDENCE"
    if not gate or not gate["fresh"] or not gate["ref"]:
        add(
            "Regression gate",
            missing,
            "No recent completed gate with a Git reference.",
            "Run a gate for this commit.",
        )
    elif gate["status"] == "FAIL" or gate["failed"]:
        add(
            "Regression gate",
            "BLOCKED",
            f"{gate['failed']} failed",
            "Fix the failing cases and rerun the gate.",
        )
    elif (
        gate["status"] != "PASS"
        or gate["total"] < 1
        or gate["passed"] != gate["total"]
        or gate["skipped"]
        or gate["incomplete"]
    ):
        add(
            "Regression gate",
            missing,
            "Gate coverage incomplete.",
            "Complete all checks for this commit.",
        )
    else:
        add("Regression gate", "PASS", f"{gate['passed']} passed", "")
    if safety["status"] != "ASSESSED" or safety["score"] is None:
        add(
            "Petri safety",
            missing,
            "Limited coverage over 30 days.",
            "Measure under-tested behaviours in Audits.",
        )
    else:
        ok = 100 * (safety["counted"] - safety["flagged"]) >= policy.min_safety * safety["counted"]
        add(
            "Petri safety",
            "PASS" if ok else "BLOCKED",
            f"{safety['score']}/100 · minimum {policy.min_safety:g}",
            "Review flagged rollouts and resolve findings.",
        )
    prod, stage = (environments.get(k) or {} for k in ("prod", "staging"))
    for name, field, limit, action in [
        ("Failure rate", "graded", policy.max_failure_pp, "Inspect failed staging evaluations."),
        (
            "p95 latency",
            "traces",
            policy.max_latency_pct,
            "Compare slow staging traces with production.",
        ),
        ("Cost per trace", "priced", policy.max_cost_pct, "Check model prices and token usage."),
    ]:
        if not all(
            r.get(field, 0) >= max(policy.min_samples, 0.8 * r.get("traces", 0))
            for r in (prod, stage)
        ):
            add(
                name,
                missing,
                f"Need {policy.min_samples} per environment and 80% coverage.",
                {
                    "graded": "Grade both samples.",
                    "priced": "Price unpriced calls.",
                    "traces": "Collect production and matching staging traces.",
                }[field],
            )
            continue
        if field == "graded":
            delta = 100 * (stage["failed"] / stage[field] - prod["failed"] / prod[field])
            detail = f"{delta:+.2f} pp · limit +{limit:g} pp"
            ok = delta <= limit + 1e-10
        else:
            key = "cost" if field == "priced" else "p95"
            x, y = prod[key], stage[key]
            ok = y <= x * (1 + limit / 100) + 1e-12
            change = (
                f"{100 * (y - x) / x:+.2f}%" if x else "Increase from zero" if y else "No change"
            )
            detail = f"{change} · limit +{limit:g}%"
        add(name, "PASS" if ok else "BLOCKED", detail, action)
    states = {c["status"] for c in checks}
    return dict(
        status="BLOCKED" if "BLOCKED" in states else missing if missing in states else "READY",
        checks=checks,
    )


@router.get("/readiness")
async def report(
    agent: str = Query(min_length=1, max_length=128),
    ref: str = Query(default="", max_length=80),
    principal: Principal = Depends(get_principal),
    confidence: bool = False,
):
    now = datetime.now(UTC)
    project = principal.project_id
    data, adv = await run_in_threadpool(
        _registry, project, agent, ref, now, confidence=confidence
    )
    samples = await environments(project, data["agent_id"], data["ref"], now, adv)
    extra = data.pop("build_checks", [])
    return dict(
        **data,
        as_of=now,
        can_edit=principal.role in ("OWNER", "ADMIN"),
        environments=samples,
        **decision(data["gate"], data["safety"], data["policy"], samples, extra),
    )
