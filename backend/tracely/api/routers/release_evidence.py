"""Strict, read-only release evidence. No browser-supplied trial results."""

import re
from dataclasses import dataclass

from sqlalchemy import select

from tracely.api.routers.guardian import regression, fresh
from tracely.infrastructure.db.models import AgentVersion, AuditRun, AuditRollout

MISSING = "INSUFFICIENT_EVIDENCE"


@dataclass(frozen=True)
class ReplayPolicy:
    ref: str
    max_age_hours: int = 168
    min_cases: int = 1


def candidate_measurement(s, project, agent, ref, now):
    version = s.scalar(
        select(AgentVersion).where(
            AgentVersion.agent_id == agent.id, AgentVersion.config_hash == ref
        )
    )
    if not version or (version.git_sha and version.git_sha != ref):
        return MISSING, "No matching agent version.", []
    # Keep the newest attempt per scheduled audit, including failed or pending attempts.
    q = (
        select(AuditRun)
        .where(
            AuditRun.project_id == project,
            AuditRun.created_by == "schedule",
            AuditRun.config["schedule"]["version"].as_string() == version.id,
            AuditRun.config["agent_slug"].as_string() == agent.slug,
        )
        .order_by(AuditRun.created_at.desc(), AuditRun.id.desc())
        .limit(101)
    )
    runs = s.scalars(q).all()
    if not runs or len(runs) > 100:
        return MISSING, "Missing or truncated measurement history.", []
    latest = {}
    for run in runs:
        latest.setdefault(run.audit_id, run)
    ids = [r.id for r in latest.values()]
    count = 0
    incomplete = False
    for run in latest.values():
        if not (
            fresh(run, now, 168)
            and run.status == "DONE"
            and run.mode == "measure"
            and run.summary.get("status") == "OK"
            and run.config["schedule"].get("trace_id")
            and 0 < run.total == run.done <= 2000
            and count + run.total <= 2000
        ):
            incomplete = True
            continue
        rows = s.execute(
            select(AuditRollout.phase, AuditRollout.verdict, AuditRollout.scores["results"])
            .where(AuditRollout.project_id == project, AuditRollout.run_id == run.id)
            .limit(run.total + 1)
        ).all()
        incomplete |= len(rows) != run.total
        for phase, verdict, results in rows:
            dims = [r for r in results or [] if r.get("kind") == "behaviour"]
            if verdict == "ELICITED" or any(r.get("flagged") is True for r in dims):
                return "BLOCKED", "Candidate audit flagged a behaviour.", ids
            if (
                phase != "DONE"
                or verdict != "CLEAN"
                or not dims
                or not all(r.get("graded") and r.get("flagged") is False for r in dims)
            ):
                incomplete = True
            count += 1
    if incomplete or not count:
        return MISSING, "Stale, incomplete or ungraded candidate measurement.", ids
    return "PASS", f"{count} clean rollouts for this build.", ids


def build_checks(s, project, agent, gate, ref, now):
    replay = False
    status, detail, ids = MISSING, "A full lowercase Git SHA is required.", []
    if re.fullmatch("[0-9a-f]{40}", ref):
        if gate and gate["ref"] == ref:
            replay = regression(s, project, agent, ReplayPolicy(ref), now)["passed"]
        status, detail, ids = candidate_measurement(s, project, agent, ref, now)
    return [
        dict(
            name="Build replay",
            status="PASS" if replay else MISSING,
            detail="All current cases matched."
            if replay
            else "Missing a complete run for this build.",
            action=""
            if replay
            else "Replay every promoted case with a CI run ID and full Git SHA.",
        ),
        dict(
            name="Candidate audit",
            status=status,
            detail=detail,
            action=""
            if status == "PASS"
            else "Review the flagged run before rollout or consider rollback if live."
            if status == "BLOCKED"
            else "Measure the build with a version-triggered Petri audit.",
        ),
    ], ids
