"""Activation milestones (W6): the durable, per-workspace record of the first time each real
outcome happened — emitted from confirmed successful operations, never from a button click.

    first_trace_received     a non-internal trace was ingested
    first_check_completed    an evaluator produced a result on a trace
    source_failure_confirmed a promoted case's source fails its contract
    case_reproduced          a candidate replay under recorded execution reproduced the failure
    candidate_verified       a specific candidate passed the contract (mark_verified)
    ci_check_completed       a run-scoped gate finished PASS or FAIL with cases in it

Each row says whether it came from SAMPLE data (the seeded demo / anything stamped
`tracely.sample`), the integration path, and how long after the workspace's first trace it
landed. Idempotent: the first occurrence wins, retries are no-ops — except that the first REAL
occurrence replaces a sample one (see `record`). Mirrored to PostHog when a
server key is configured — identity and durations only, never prompts/outputs/content.
"""

from __future__ import annotations

from datetime import datetime, timezone

import structlog
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tracely.config import settings
from tracely.infrastructure.db.models import EvaluationCase, GateCase, GateRun, ProjectMilestone
from tracely.infrastructure.db.repositories import agent_slug

log = structlog.get_logger()

MILESTONES = (
    "first_trace_received",
    "first_check_completed",
    "source_failure_confirmed",
    "case_reproduced",
    "candidate_verified",
    "ci_check_completed",
)
SAMPLE_ENVS = frozenset({"demo", "sample"})


def is_sample(spans: list[dict]) -> bool:
    """Sample data is anything the seeded demo produced (`TRACELY_SAMPLE` stamps every span
    `tracely.sample=true`) or a run tagged env demo/sample."""
    for s in spans:
        meta = s.get("metadata") or {}
        if str(meta.get("tracely.sample", "")).lower() in ("true", "1"):
            return True
        if str(s.get("env") or "") in SAMPLE_ENVS:
            return True
    return False


def integration_of(spans: list[dict]) -> str:
    """The instrumentation path, from what the first span says about itself (scope name / SDK
    language / source) — e.g. `tracely`, `openinference.instrumentation.openai`, `otlp`."""
    for s in spans:
        scope = str(s.get("scope_name") or "")
        if scope:
            return scope[:64]
        lang = str(s.get("telemetry_sdk_language") or "")
        if lang:
            return f"otlp:{lang}"[:64]
    return str((spans[0].get("source") if spans else "") or "unknown")[:64]


def record(
    session: Session,
    project_id: str,
    name: str,
    *,
    sample: bool = False,
    integration: str = "",
    meta: dict | None = None,
) -> bool:
    """Record the first occurrence of `name` for the workspace. Returns True when this call was
    the first. Commits its own row; never raises (activation must not fail the operation).

    A real occurrence replaces a SAMPLE one. This keeps setup accurate even in workspaces
    seeded with demo data before their first real trace. A real row is final."""
    if name not in MILESTONES:
        raise ValueError(f"unknown milestone {name}")
    try:
        existing = session.get(ProjectMilestone, (project_id, name))
        if existing is not None and (sample or not existing.sample):
            return False
        now = datetime.now(timezone.utc)
        first = session.get(ProjectMilestone, (project_id, "first_trace_received"))
        elapsed = None
        # A real milestone is timed from the real first trace, never from the demo's.
        if (
            name != "first_trace_received" and first is not None and first.first_at is not None
            and (sample or not first.sample)
        ):
            elapsed = int((now - first.first_at.replace(tzinfo=first.first_at.tzinfo or timezone.utc)).total_seconds() * 1000)
        if existing is None:
            session.add(
                ProjectMilestone(
                    project_id=project_id, name=name, first_at=now, sample=sample,
                    integration=integration[:64], elapsed_ms=elapsed, meta=meta or {},
                )
            )
        else:  # a sample row, and this occurrence is real
            existing.first_at, existing.sample = now, False
            existing.integration, existing.elapsed_ms = integration[:64], elapsed
            existing.meta = meta or {}
        session.commit()
    except Exception as exc:  # a second writer won the race, or the table is missing
        session.rollback()
        log.warning("milestone_record_failed", project_id=project_id, name=name, error=str(exc))
        return False
    _capture(project_id, name, sample, integration, elapsed)
    return True


def record_own(project_id: str, name: str, **kw) -> bool:
    """`record` in a session of its own. Callers in the middle of their own transaction (the
    gate, a promote) must use this: a milestone write can never roll back — or commit — the
    operation it observes."""
    try:
        from tracely.infrastructure.db.engine import SyncSessionLocal

        with SyncSessionLocal() as s:
            return record(s, project_id, name, **kw)
    except Exception as exc:  # noqa: BLE001
        log.warning("milestone_record_failed", project_id=project_id, name=name, error=str(exc))
        return False


def _capture(project_id: str, name: str, sample: bool, integration: str, elapsed_ms: int | None) -> None:
    if not settings.posthog_api_key:
        return
    try:
        import posthog

        posthog.api_key = settings.posthog_api_key
        posthog.host = settings.posthog_host
        posthog.capture(
            distinct_id=f"project:{project_id}",
            event=f"milestone:{name}",
            properties={
                "project_id": project_id, "sample": sample, "integration": integration,
                "elapsed_ms": elapsed_ms,
            },
        )
    except Exception as exc:  # noqa: BLE001 — analytics must never fail the product
        log.warning("milestone_capture_failed", name=name, error=str(exc))


def _setup_links(session: Session, project_id: str, row: ProjectMilestone | None) -> dict:
    """Only return scoped navigation and outcomes, never arbitrary milestone metadata."""
    if not row or row.sample:
        return {}
    meta = row.meta or {}
    if row.name == "first_trace_received":
        return {"agent": agent_slug(session, project_id, meta.get("agent_id") or "")}
    if row.name == "ci_check_completed":
        return {"gate_id": meta.get("gate_id"), "status": meta.get("status")}
    if row.name != "source_failure_confirmed" or not meta.get("case_id"):
        return {}
    case = session.get(EvaluationCase, meta["case_id"])
    if not case or case.project_id != project_id or case.status != "PROMOTED":
        return {}
    info = {
        "case_id": case.id, "agent": agent_slug(session, project_id, case.agent_id),
        "verified": bool(case.verified_candidate_trace_id and case.verified_case_version == case.version),
    }
    # A local replay can complete a gate too. Only describe a PR if we have its revision,
    # run-scoped pairing and a graded result for the current recording of this case.
    pr = session.execute(
        select(GateRun, GateCase).join(GateCase, GateCase.gate_run_id == GateRun.id)
        .where(GateRun.project_id == project_id, GateRun.agent_id == case.agent_id,
               GateCase.evaluation_case_id == case.id, GateRun.pr_number > 0,
               GateRun.run_id != "", GateRun.git_ref != "")
        .order_by(GateRun.created_at.desc()).limit(1)
    ).first()
    if pr:
        gate, result = pr
        detail = result.detail or {}
        if (gate.status in ("PASS", "FAIL") and result.verdict in ("PASS", "FAIL")
                and (detail.get("provenance") or {}).get("pairing") == "run"
                and detail.get("case_version") == case.version
                and detail.get("artifact_digest") == case.artifact_digest):
            info.update(pr=gate.pr_number, gate_id=gate.id, status=gate.status)
    return info


def for_project(session: Session, project_id: str) -> list[dict]:
    rows = session.execute(
        select(ProjectMilestone).where(ProjectMilestone.project_id == project_id)
    ).scalars()
    by_name = {r.name: r for r in rows}
    return [
        {
            "name": n,
            "first_at": by_name[n].first_at.isoformat() if n in by_name and by_name[n].first_at else None,
            "sample": by_name[n].sample if n in by_name else None,
            "integration": by_name[n].integration if n in by_name else "",
            "elapsed_ms": by_name[n].elapsed_ms if n in by_name else None,
            **_setup_links(session, project_id, by_name.get(n)),
            "trace_id": (by_name[n].meta or {}).get("trace_id")
            if n == "first_trace_received" and n in by_name and not by_name[n].sample else None,
        }
        for n in MILESTONES
    ]


def funnel(session: Session) -> dict:
    """Deployment-wide counts per milestone, real vs sample, plus the drop-off between
    consecutive milestones — the founder's view, no analytics subsystem required."""
    rows = session.execute(
        select(ProjectMilestone.name, ProjectMilestone.sample, func.count())
        .group_by(ProjectMilestone.name, ProjectMilestone.sample)
    ).all()
    counts = {n: {"real": 0, "sample": 0} for n in MILESTONES}
    for name, sample, c in rows:
        if name in counts:
            counts[name]["sample" if sample else "real"] += int(c)
    steps = []
    prev = None
    for n in MILESTONES:
        real = counts[n]["real"]
        steps.append({
            "name": n, **counts[n],
            "drop_off": (prev - real) if prev is not None else None,
        })
        prev = real
    return {"steps": steps, "projects_started": counts["first_trace_received"]["real"]}
