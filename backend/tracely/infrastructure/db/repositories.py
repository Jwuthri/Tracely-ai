"""Postgres query functions for the API layer (sync sessions).

EVERY SQLAlchemy query the sync routers/services need lives here — callers open a
`SyncSessionLocal()` (owning the transaction boundary), pass the session in, and keep zero
query-building in route handlers. Functions are grouped by aggregate; they return ORM objects
(or light tuples) — HTTP serialization stays at the edge.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import case, delete, desc, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tracely.domain.billing import PLAN_FREE

from tracely.infrastructure.db import incidents
from tracely.infrastructure.db.models import (
    Agent,
    AssistantChat,
    AgentEndpoint,
    AgentVersion,
    Audit,
    AuditRollout,
    AuditRun,
    AuditReview,
    NearMiss,
    AuditScan,
    AuditScanResult,
    AuditSchedule,
    AuditSeed,
    AuditTask,
    CaseReplay,
    ClusterMember,
    ConsensusVote,
    StudySchedule,
    StudyResult,
    TeamRecording,
    ConversationAgent,
    CostRecovery,
    EvalChainProgress,
    EvaluationCase,
    EvaluationSuite,
    EvaluationSuiteCase,
    Evaluator,
    EvaluatorRevision,
    ExperimentKey,
    DatasetVersion,
    PythonRun,
    PythonResult,
    PlaygroundCell,
    PlaygroundRun,
    PromptLabel,
    PromptVersion,
    FailureCluster,
    FailureEmbedding,
    GateCase,
    GateRun,
    Incident,
    IngestKey,
    Invitation,
    Membership,
    MetaAnalysis,
    Monitor,
    MonitorExecution,
    MonitorStep,
    Organization,
    OrgMembership,
    Project,
    ProjectMilestone,
    ProjectModel,
    RollingSummary,
    Scenario,
    ScoreAnnotation,
    ShareRevocation,
    UsageCounter,
)

# ── projects (workspaces) ─────────────────────────────────────────────────────


def project_get(s: Session, project_id: str) -> Project | None:
    return s.get(Project, project_id)


def organization_get(s: Session, organization_id: str) -> Organization | None:
    return s.get(Organization, organization_id) if organization_id else None


def organization_by_stripe_customer(s: Session, customer_id: str) -> Organization | None:
    """The account a Stripe customer id belongs to — the webhook's primary lookup."""
    if not customer_id:
        return None
    return s.execute(
        select(Organization).where(Organization.stripe_customer_id == customer_id)
    ).scalar_one_or_none()


# ── usage counters (hosted-cloud trace quota; see services/quota_service.py) ──


def usage_increment(s: Session, project_id: str, period: str, n: int) -> None:
    """Add `n` newly-seen traces to this project's month. UPDATE-then-INSERT (with the savepoint
    IntegrityError fallback) instead of dialect `ON CONFLICT`, so the SQLite test harness runs
    the same code Postgres does. Caller commits."""
    if n <= 0:
        return
    updated = s.execute(
        update(UsageCounter)
        .where(UsageCounter.project_id == project_id, UsageCounter.period == period)
        .values(traces=UsageCounter.traces + n)
    ).rowcount
    if updated:
        return
    try:
        with s.begin_nested():
            s.add(UsageCounter(project_id=project_id, period=period, traces=n))
    except IntegrityError:
        # Two workers raced on the month's first row — the loser folds into the winner's.
        s.execute(
            update(UsageCounter)
            .where(UsageCounter.project_id == project_id, UsageCounter.period == period)
            .values(traces=UsageCounter.traces + n)
        )


def project_siblings(s: Session, project_id: str) -> list[str]:
    """Other workspaces in the same organization, oldest first. Empty for an org-less project."""
    org_id = s.execute(
        select(Project.organization_id).where(Project.id == project_id)
    ).scalar_one_or_none()
    if not org_id:
        return []
    return list(
        s.execute(
            select(Project.id)
            .where(Project.organization_id == org_id, Project.id != project_id)
            .order_by(Project.created_at, Project.id)
        ).scalars()
    )


def organization_projects(s: Session, organization_id: str) -> list[str]:
    return list(
        s.execute(
            select(Project.id)
            .where(Project.organization_id == organization_id)
            .order_by(Project.created_at, Project.id)
        ).scalars()
    )


def organization_delete(s: Session, organization_id: str) -> dict[str, int]:
    """Delete the organization row itself. Its workspaces must already be gone — the caller
    deletes each one through `project_delete` so ClickHouse events and S3 blobs go with it, which
    a database cascade could never do."""
    counts: dict[str, int] = {}
    for key, stmt in (
        ("organization_memberships",
         delete(OrgMembership).where(OrgMembership.organization_id == organization_id)),
        ("invitations",
         delete(Invitation).where(Invitation.organization_id == organization_id)),
        ("organizations", delete(Organization).where(Organization.id == organization_id)),
    ):
        n = int(s.execute(stmt).rowcount or 0)
        if n:
            counts[key] = n
    s.commit()
    return counts


def project_delete(
    s: Session, project_id: str, *, usage_heir_id: str | None
) -> dict[str, int]:
    """Delete a workspace outright: its trace-derived data, its configuration, and the row itself.

    `project_data_delete` handles everything derived; this adds what that deliberately keeps —
    ingest keys, evaluators, monitors, the legacy per-project membership/invitation rows — and
    then the project.

    `usage_heir_id` is a surviving workspace in the same org that INHERITS this one's
    `usage_counters`. Without that, deleting a workspace would zero its share of the org's
    monthly quota, making "create workspace → burn quota → delete it" an unlimited free tier.
    The caller guarantees an heir exists by refusing to delete an org's last workspace. `None` is
    only for deleting the whole organization, where there is nothing left to charge.
    """
    counts = project_data_delete(s, project_id)  # commits its own half

    if usage_heir_id:
        for row in s.execute(
            select(UsageCounter).where(UsageCounter.project_id == project_id)
        ).scalars():
            usage_increment(s, usage_heir_id, row.period, int(row.traces))

    def wipe(key: str, stmt) -> None:
        n = int(s.execute(stmt).rowcount or 0)
        if n:
            counts[key] = counts.get(key, 0) + n

    # Saved workflows are workspace configuration. Incident drafts only use fictional templates.
    from tracely.infrastructure.db.chatgpt import ChatGPTConnection
    from tracely.infrastructure.db.dashboards import Dashboard
    from tracely.infrastructure.db.scenario_library import LibraryVersion
    wipe("chatgpt_connections",
         delete(ChatGPTConnection).where(ChatGPTConnection.project_id == project_id))
    wipe("dashboards", delete(Dashboard).where(Dashboard.project_id == project_id))
    wipe("scenario_library_versions",
         delete(LibraryVersion).where(LibraryVersion.project_id == project_id))
    # Applications fetch these at run time, so a data wipe keeps them. Labels first: they FK versions.
    wipe("prompt_labels", delete(PromptLabel).where(PromptLabel.project_id == project_id))
    wipe("prompt_versions", delete(PromptVersion).where(PromptVersion.project_id == project_id))
    wipe("usage_counters", delete(UsageCounter).where(UsageCounter.project_id == project_id))
    # AgentEndpoint carries project_id as well as agent_id; the derived wipe only clears the ones
    # reachable through an agent, so any orphan would block the project delete on its FK.
    wipe("agent_endpoints", delete(AgentEndpoint).where(AgentEndpoint.project_id == project_id))
    wipe("evaluators", delete(Evaluator).where(Evaluator.project_id == project_id))
    # Audits and their seeds are configuration, like evaluators: kept by a data wipe (their runs
    # are not — see `project_data_delete`), gone with the workspace. Seeds first: they FK audits.
    wipe("audit_seeds", delete(AuditSeed).where(AuditSeed.project_id == project_id))
    wipe("audits", delete(Audit).where(Audit.project_id == project_id))
    # Explicit, though the monitor FK cascades: both rows also FK `projects`, and relying on a
    # cascade through a different table is how the next such table gets forgotten.
    wipe("monitor_executions", delete(MonitorExecution).where(MonitorExecution.project_id == project_id))
    wipe("monitors", delete(Monitor).where(Monitor.project_id == project_id))
    # Activation milestones FK `projects` with no cascade: left behind, they made the final
    # DELETE below a ForeignKeyViolation for every workspace that had ever received a trace.
    wipe("project_milestones", delete(ProjectMilestone).where(ProjectMilestone.project_id == project_id))
    wipe("project_models", delete(ProjectModel).where(ProjectModel.project_id == project_id))
    wipe("experiment_keys", delete(ExperimentKey).where(ExperimentKey.project_id == project_id))
    wipe("ingest_keys", delete(IngestKey).where(IngestKey.project_id == project_id))
    wipe("memberships", delete(Membership).where(Membership.project_id == project_id))
    wipe("invitations", delete(Invitation).where(Invitation.project_id == project_id))
    wipe("projects", delete(Project).where(Project.id == project_id))
    s.commit()
    return counts


def usage_traces(s: Session, project_id: str, period: str) -> int:
    row = s.get(UsageCounter, (project_id, period))
    return int(row.traces) if row else 0


def project_rolling_summary_config_get(s: Session, project_id: str) -> dict:
    proj = project_get(s, project_id)
    cfg = proj.rolling_summary_config if proj else None
    return dict(cfg) if isinstance(cfg, dict) else {}


def project_rolling_summary_config_set(s: Session, project_id: str, config: dict) -> dict:
    proj = project_get(s, project_id)
    if proj is None:
        return {}
    proj.rolling_summary_config = config or None
    s.commit()
    return dict(config)


def project_assistant_model_get(s: Session, project_id: str) -> str | None:
    """This workspace's own assistant model, or None for the server default."""
    proj = project_get(s, project_id)
    return proj.assistant_model if proj else None


def project_assistant_model_set(s: Session, project_id: str, model: str | None) -> bool:
    """Set (or, with None, clear back to the server default). False if the project is gone."""
    proj = project_get(s, project_id)
    if proj is None:
        return False
    proj.assistant_model = model
    s.commit()
    return True


def project_models_list(s: Session, project_id: str) -> list[str]:
    """The model ids this workspace added from OpenRouter's catalog, oldest first."""
    rows = s.execute(
        select(ProjectModel.model_id)
        .where(ProjectModel.project_id == project_id)
        .order_by(ProjectModel.added_at, ProjectModel.model_id)
    )
    return [r[0] for r in rows]


def project_models_add(s: Session, project_id: str, model_id: str) -> bool:
    """Add a model to the workspace's list. Idempotent: adding one twice keeps the first row.
    False if the project is gone."""
    if project_get(s, project_id) is None:
        return False
    if s.get(ProjectModel, (project_id, model_id)) is None:
        s.add(ProjectModel(project_id=project_id, model_id=model_id))
        try:
            s.commit()
        except IntegrityError:  # the same add, racing from a second tab: already there
            s.rollback()
    return True


def project_models_remove(s: Session, project_id: str, model_id: str) -> bool:
    """Remove an added model. False when the workspace never added it."""
    row = s.get(ProjectModel, (project_id, model_id))
    if row is None:
        return False
    s.delete(row)
    s.commit()
    return True


def set_ingestion_warning(s: Session, project_id: str, minutes: int | None) -> None:
    project = project_get(s, project_id)
    if project is None:
        raise LookupError("project unavailable")
    project.ingestion_warning_minutes = minutes
    s.commit()


def project_ui_prefs_get(s: Session, project_id: str) -> dict:
    """This workspace's UI defaults (`{}` when unset or the project is gone)."""
    proj = s.get(Project, project_id)
    return dict(proj.ui_prefs) if proj and isinstance(proj.ui_prefs, dict) else {}


def project_ui_prefs_set(s: Session, project_id: str, prefs: dict) -> dict:
    """Replace this workspace's UI defaults. Returns what was stored."""
    proj = s.get(Project, project_id)
    if proj is None:
        return {}
    proj.ui_prefs = prefs
    s.commit()
    return prefs


def project_set_openrouter_key(s: Session, project_id: str, encrypted: str | None) -> bool:
    """Set (or, with `encrypted=None`, clear) this workspace's own OpenRouter key. Returns False
    if the project doesn't exist."""
    proj = s.get(Project, project_id)
    if proj is None:
        return False
    proj.openrouter_api_key_encrypted = encrypted
    s.commit()
    return True


# ── evaluators (= evaluation columns) ─────────────────────────────────────────


def evaluators_list(s: Session, project_id: str) -> list[Evaluator]:
    return list(
        s.execute(
            select(Evaluator)
            .where(Evaluator.project_id == project_id)
            .order_by(Evaluator.created_at)
        ).scalars()
    )


def evaluator_get(s: Session, project_id: str, evaluator_id: str) -> Evaluator | None:
    e = s.get(Evaluator, evaluator_id)
    return e if e and e.project_id == project_id else None


def agent_slug(s: Session, project_id: str, agent_id: str) -> str:
    """The slug for an agent id within a project ("" if unknown) — used to match an evaluator's
    `target_agent` (a human-set slug) against a trace whose spans carry the agent id."""
    if not agent_id:
        return ""
    a = s.get(Agent, agent_id)
    return a.slug if a and a.project_id == project_id else ""


def agents_list(s: Session, project_id: str) -> list[Agent]:
    """A project's registered agents (for the meta-analysis agent selector), newest first."""
    return list(
        s.execute(
            select(Agent).where(Agent.project_id == project_id).order_by(desc(Agent.created_at))
        ).scalars()
    )


def agent_ids_with_work(s: Session, project_id: str) -> set[str]:
    """Agents that already carry authored/derived work — a scenario or a regression case.

    Paired with the trace-owner set in the agent pickers: an agent whose traces aged out or were
    deleted must not disappear from the Scenario / CI-gate selectors, or its scenarios and cases
    become unreachable from the UI while still being there.
    """
    scen = s.execute(
        select(Scenario.agent_id).where(Scenario.project_id == project_id).distinct()
    ).scalars()
    cases = s.execute(
        select(EvaluationCase.agent_id).where(EvaluationCase.project_id == project_id).distinct()
    ).scalars()
    return {a for a in [*scen, *cases] if a}


def agents_prune(s: Session, project_id: str, keep_ids: set[str]) -> list[str]:
    """Delete the project's agents that have no spans left and nothing pointing at them; returns
    the slugs removed.

    Agent rows are derived data — ingest upserts one per DECLARED agent name — so a row whose spans
    are gone (or that an older, name-inferring attribution rule invented) is junk. Anything still
    referenced (a scenario, a regression case, a configured endpoint) raises a ForeignKeyViolation
    on delete and is kept instead: one SAVEPOINT per agent turns that into "skip", so this never
    needs a hand-maintained list of the tables that point at `agents`.
    """
    pruned: list[str] = []
    for a in s.execute(select(Agent).where(Agent.project_id == project_id)).scalars().all():
        if a.id in keep_ids:
            continue
        try:
            with s.begin_nested():
                s.execute(delete(AgentVersion).where(AgentVersion.agent_id == a.id))
                s.execute(delete(Agent).where(Agent.id == a.id))
            pruned.append(a.slug)
        except IntegrityError:
            continue
    s.commit()
    return pruned


def agent_in_project(s: Session, project_id: str, agent_id: str) -> Agent | None:
    """An agent by id, scoped to the project (None if unknown / cross-tenant)."""
    a = s.get(Agent, agent_id)
    return a if a and a.project_id == project_id else None


def evaluator_score_names(s: Session, project_id: str) -> set[str]:
    return set(
        s.execute(select(Evaluator.score_name).where(Evaluator.project_id == project_id)).scalars()
    )


def advisory_score_names(s: Session, project_id: str) -> list[str]:
    """Score names of evaluators marked `config.advisory` — a FAIL on these is recorded and shown but
    does NOT flip a trace/turn/session/trend to failing (e.g. the subjective answer-quality judge).
    The per-evaluator replacement for the old hardcoded `name != 'tracely.run.quality'` magic string;
    the read layer excludes these names uniformly (see `domain.evaluation.verdict`)."""
    return [
        r.score_name
        for r in s.execute(select(Evaluator).where(Evaluator.project_id == project_id)).scalars()
        if (r.config or {}).get("advisory") is True
    ]


def evaluator_create(
    s: Session,
    project_id: str,
    *,
    name: str,
    description: str,
    kind: str,
    level: str,
    enabled: bool,
    config: dict,
    score_name: str = "",
) -> Evaluator:
    """Insert an evaluator; `score_name` (the stable scores key) is derived from the name when
    not given, and de-collided with a numeric suffix within the project."""
    taken = evaluator_score_names(s, project_id)
    resolved = (score_name or "").strip() or _slug_score_name(name)
    if resolved in taken:
        base, n = resolved, 2
        while f"{base}_{n}"[:80] in taken:
            n += 1
        resolved = f"{base}_{n}"[:80]
    e = Evaluator(
        revised_at=datetime.now(UTC),
        id=str(uuid4()),
        project_id=project_id,
        name=name.strip(),
        description=description.strip(),
        kind=kind,
        score_name=resolved,
        level=level,
        enabled=enabled,
        config=config or {},
    )
    s.add(e)
    s.commit()
    s.refresh(e)
    return e


_EDITABLE = ("name", "description", "level", "enabled", "target_agent", "target_env", "sampling", "config")


def evaluator_for_update(s: Session, project_id: str, evaluator_id: str) -> Evaluator | None:
    return s.scalar(select(Evaluator).where(
        Evaluator.id == evaluator_id, Evaluator.project_id == project_id
    ).with_for_update().execution_options(populate_existing=True))


def evaluator_revision(s: Session, e: Evaluator, revision: int) -> dict | None:
    if revision == e.revision:
        return {k: getattr(e, k) for k in _EDITABLE}
    prior = s.get(EvaluatorRevision, (e.id, revision))
    return prior.snapshot if prior else None


def evaluator_history(s: Session, e: Evaluator, before: int | None) -> list[dict]:
    # The first version of a pre-existing evaluator starts at migration. Its actual
    # last edit time before that is unknown, so only date changes we observed.
    items = []
    if before is None:
        items.append({**evaluator_revision(s, e, e.revision), "revision": e.revision,
                      "saved_at": e.revised_at, "restored_from": e.restored_from})
    versions = s.scalars(select(EvaluatorRevision).where(
        EvaluatorRevision.evaluator_id == e.id,
        EvaluatorRevision.revision < min(before or e.revision, e.revision),
    ).order_by(EvaluatorRevision.revision.desc()).limit(30))
    return items + [{**v.snapshot, "revision": v.revision, "saved_at": v.saved_at,
                     "restored_from": v.restored_from} for v in versions]


def evaluator_update(
    s: Session, e: Evaluator, patch: dict, *, restored_from: int | None = None,
) -> Evaluator:
    """Archive the locked row and advance it in the same transaction."""
    old = evaluator_revision(s, e, e.revision)
    if restored_from is None and all(old[k] == value for k, value in patch.items()):
        return e
    s.add(EvaluatorRevision(
        evaluator_id=e.id, revision=e.revision, snapshot=old,
        saved_at=e.revised_at, restored_from=e.restored_from,
    ))
    for field_name, value in patch.items():
        setattr(e, field_name, value)
    e.revision += 1
    e.revised_at = datetime.now(UTC)
    e.restored_from = restored_from
    # Return exactly the change we made. Refreshing after releasing the lock
    # could surface another editor's next revision in this response.
    s.flush()
    s.expunge(e)
    s.commit()
    return e


def evaluator_delete(s: Session, project_id: str, evaluator_id: str) -> bool:
    e = evaluator_get(s, project_id, evaluator_id)
    if e is None:
        return False
    # Its sequential progress goes with it: a column re-created under the same score_name would
    # otherwise resume a chain (and seed a payload) from the one that was deleted.
    s.execute(delete(EvalChainProgress).where(
        EvalChainProgress.project_id == project_id, EvalChainProgress.score_name == e.score_name,
    ))
    s.delete(e)
    s.commit()
    return True


def chain_progress_load(s: Session, project_id: str, thread_id: str) -> dict[str, dict]:
    """Every sequential metric's progress through this thread:
    `{score_name: {turn_ids, last_payload}}` (missing metric → no progress yet)."""
    rows = s.execute(
        select(EvalChainProgress).where(
            EvalChainProgress.project_id == project_id,
            EvalChainProgress.thread_id == thread_id,
        )
    ).scalars()
    return {
        r.score_name: {
            "turn_ids": list(r.turn_ids or []),
            "last_payload": r.last_payload,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        }
        for r in rows
    }


def chain_progress_set(
    s: Session,
    project_id: str,
    score_name: str,
    thread_id: str,
    turn_ids: list[str],
    last_payload: dict | None,
) -> None:
    """Upsert one metric's progress (called after each newly graded turn, so a crashed pass
    resumes from the last recorded turn instead of forgetting the whole pass)."""
    row = s.get(EvalChainProgress, (project_id, score_name, thread_id))
    if row is None:
        row = EvalChainProgress(
            project_id=project_id, score_name=score_name, thread_id=thread_id
        )
        s.add(row)
    row.turn_ids = list(turn_ids)
    row.last_payload = last_payload
    s.commit()


def chain_progress_clear(
    s: Session, project_id: str, thread_id: str, score_names: list[str] | None = None
) -> None:
    """Forget progress for a thread (all metrics, or the named ones) — the companion to
    resetting the durable conversation: the next pass rebuilds from turn 1."""
    stmt = delete(EvalChainProgress).where(
        EvalChainProgress.project_id == project_id,
        EvalChainProgress.thread_id == thread_id,
    )
    if score_names:
        stmt = stmt.where(EvalChainProgress.score_name.in_(score_names))
    s.execute(stmt)
    s.commit()


def _flat_config(config: dict | None) -> dict:
    """A spec's config as ONE flat dict — the runner's contract (`base.dispatch` passes it to the
    evaluator whole). Old rows nested structural knobs under `config.params`
    ({"check": "latency", "params": {"budget_ms": …}}); fold that layer away here, the single
    place specs enter the runner, so every evaluator reads one shape and the runtime-injected
    `CFG_*` keys can never be lost to the narrowing that used to happen at dispatch."""
    config = config or {}
    params = config.get("params")
    if not isinstance(params, dict):
        return config
    return {k: v for k, v in {**config, **params}.items() if k != "params"}


def evaluator_enabled_specs(
    s: Session, project_id: str, evaluator_ids: list[str] | None = None
) -> list[dict]:
    """The runner's view of a project's enabled evaluators (optionally narrowed by id),
    creation-ordered so sequential chaining is deterministic.

    When narrowed by `evaluator_ids`, the selection is expanded to also include any enabled
    evaluators it `config.depends_on` (transitively, by `score_name`): a dependent can't be
    graded without its prerequisites' results, so they're pulled into the run and topo-sorted
    to execute first (see `evaluation_service._topo_sort`). Disabled dependencies aren't run —
    the dependent simply grades without that context."""
    all_specs = [
        {
            "id": r.id,
            "revision": r.revision,
            "kind": r.kind,
            "config": _flat_config(r.config),
            "score_name": r.score_name,
            "level": r.level,
            # targeting + sampling — the runner applies these on the auto (on-ingest) run
            "target_agent": r.target_agent or "",
            "target_env": r.target_env or "",
            "sampling": r.sampling if r.sampling is not None else 1.0,
        }
        for r in s.execute(
            select(Evaluator)
            .where(Evaluator.project_id == project_id, Evaluator.enabled.is_(True))
            .order_by(Evaluator.created_at)
        ).scalars()
    ]
    if not evaluator_ids:
        return all_specs
    by_name = {spec["score_name"]: spec for spec in all_specs}
    wanted = set(evaluator_ids)
    selected_ids = {spec["id"] for spec in all_specs if spec["id"] in wanted}
    frontier = [spec for spec in all_specs if spec["id"] in selected_ids]
    while frontier:  # transitively pull in dependencies so prerequisites run too
        spec = frontier.pop()
        for dep_name in spec["config"].get("depends_on") or []:
            dep = by_name.get(dep_name)
            if dep and dep["id"] not in selected_ids:
                selected_ids.add(dep["id"])
                frontier.append(dep)
    return [spec for spec in all_specs if spec["id"] in selected_ids]  # creation-ordered


def _slug_score_name(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", (name or "metric").lower()).strip("_")
    return f"custom.{(base or 'metric')[:60]}"


# ── regression cases ──────────────────────────────────────────────────────────


def cases_list(
    s: Session, project_id: str, limit: int | None = None, offset: int = 0
) -> list[EvaluationCase]:
    q = (
        select(EvaluationCase)
        .where(EvaluationCase.project_id == project_id)
        .order_by(desc(EvaluationCase.created_at), EvaluationCase.id)
    )
    if limit is not None:
        q = q.limit(limit).offset(max(offset, 0))
    return list(s.execute(q).scalars())


def cases_count(s: Session, project_id: str) -> int:
    return int(
        s.execute(
            select(func.count())
            .select_from(EvaluationCase)
            .where(EvaluationCase.project_id == project_id)
        ).scalar_one()
    )


def cases_count_by_agent(s: Session, project_id: str) -> dict[str, int]:
    """`{agent_id: promoted cases}` — what the gate launcher ranks agents by and labels its
    picker with. A GROUP BY rather than a tally over the case list, so it stays correct once that
    list is paginated. PROMOTED only: those are the cases a gate actually replays."""
    return {
        aid: int(n)
        for aid, n in s.execute(
            select(EvaluationCase.agent_id, func.count())
            .where(
                EvaluationCase.project_id == project_id,
                EvaluationCase.status == "PROMOTED",
            )
            .group_by(EvaluationCase.agent_id)
        ).all()
    }


def case_get(s: Session, project_id: str, case_id: str) -> EvaluationCase | None:
    c = s.get(EvaluationCase, case_id)
    return c if c and c.project_id == project_id else None


def case_for_trace(s: Session, project_id: str, trace_id: str) -> EvaluationCase | None:
    """The case promoted FROM this trace, if any — what lets the trace page offer
    "remove from regression" instead of a second promote."""
    return (
        s.execute(
            select(EvaluationCase)
            .where(
                EvaluationCase.project_id == project_id,
                EvaluationCase.source_trace_id == trace_id,
            )
            .order_by(desc(EvaluationCase.created_at))
            .limit(1)
        )
        .scalars()
        .first()
    )


def case_last_verdicts(s: Session, project_id: str, case_ids: list[str]) -> dict[str, str]:
    """Latest verdict for each case on the current page, without loading replay details."""
    if not case_ids:
        return {}
    ranked = (
        select(
            CaseReplay.case_id,
            CaseReplay.verdict,
            func.row_number().over(
                partition_by=CaseReplay.case_id,
                order_by=(CaseReplay.created_at.desc(), CaseReplay.id.desc()),
            ).label("position"),
        )
        .join(EvaluationCase, EvaluationCase.id == CaseReplay.case_id)
        .where(EvaluationCase.project_id == project_id, CaseReplay.case_id.in_(case_ids))
        .subquery()
    )
    return dict(s.execute(
        select(ranked.c.case_id, ranked.c.verdict).where(ranked.c.position == 1)
    ).all())


def gate_case_options(s: Session, project_id: str) -> list[dict]:
    """All promoted options, without trajectories, assertions or replay history."""
    rows = s.execute(
        select(EvaluationCase.id, EvaluationCase.agent_id, EvaluationCase.title)
        .where(EvaluationCase.project_id == project_id, EvaluationCase.status == "PROMOTED")
        .order_by(EvaluationCase.created_at.desc(), EvaluationCase.id)
    )
    return [dict(row) for row in rows.mappings()]


def case_replays(s: Session, case_id: str, limit: int = 50) -> list[CaseReplay]:
    """The case's replay history, newest first. Capped: a case gated on every PR accumulates a
    replay per run for ever, and the detail page only ever shows the recent ones."""
    return list(
        s.execute(
            select(CaseReplay)
            .where(CaseReplay.case_id == case_id)
            .order_by(desc(CaseReplay.created_at))
            .limit(limit)
        ).scalars()
    )


def case_delete(s: Session, project_id: str, case_id: str) -> bool:
    """Delete one regression case plus everything that points at it (replays, suite membership,
    per-gate verdicts). False if the case is unknown or belongs to another project.

    Past gate *runs* survive with their counters intact — only the deleted case's verdict row goes,
    so a historical gate can end up listing fewer cases than its `total`. That's honest: the case
    no longer exists to explain.

    Deleting a case is the deliberate act that removes its durable artifact and fixture bundle
    from the blob store (best-effort, after the rows are gone) — routine trace retention never
    touches them. The source trace stays either way.
    """
    c = case_get(s, project_id, case_id)
    if c is None:
        return False
    fixture_key, project = c.fixture_bundle_s3_key, c.project_id
    s.execute(delete(GateCase).where(GateCase.evaluation_case_id == case_id))
    s.execute(delete(EvaluationSuiteCase).where(EvaluationSuiteCase.case_id == case_id))
    s.execute(delete(CaseReplay).where(CaseReplay.case_id == case_id))
    s.delete(c)
    s.commit()
    from tracely.config import settings
    from tracely.domain.regression.artifact import case_blob_prefix
    from tracely.infrastructure.blob import s3 as blobstore

    # `_delete_prefix` raises (so the purge task retries); here the rows are already gone, so a
    # storage hiccup must not turn a done delete into a 500. `purge_orphans` can't reach these.
    try:
        blobstore._delete_prefix(case_blob_prefix(settings.s3_event_prefix, project, case_id))
        if fixture_key:
            blobstore._delete_prefix(fixture_key)
    except Exception:
        logging.getLogger(__name__).warning("case %s: blob cleanup failed", case_id, exc_info=True)
    return True


def case_last_gate(s: Session, case_id: str) -> tuple[GateCase, GateRun] | None:
    """The most recent CI gate verdict for this case — the workspace's "inspect CI result"."""
    row = s.execute(
        select(GateCase, GateRun)
        .join(GateRun, GateRun.id == GateCase.gate_run_id)
        .where(GateCase.evaluation_case_id == case_id)
        .order_by(desc(GateRun.created_at))
        .limit(1)
    ).first()
    return (row[0], row[1]) if row else None


def cases_without_artifact(s: Session, project_id: str | None = None) -> list[EvaluationCase]:
    """Cases that have no durable artifact yet — the backfill's worklist. Deployment-wide when
    `project_id` is None (the nightly job runs across every workspace before retention sweeps)."""
    q = select(EvaluationCase).where(EvaluationCase.artifact_s3_key == "")
    if project_id is not None:
        q = q.where(EvaluationCase.project_id == project_id)
    return list(s.execute(q.order_by(EvaluationCase.created_at)).scalars())


# ── failure clusters ──────────────────────────────────────────────────────────


def clusters_list_with_agent(
    s: Session, project_id: str, min_size: int = 1,
    limit: int | None = None, offset: int = 0, *,
    sort: str = "frequency", ascending: bool = False, open_only: bool = False,
) -> list[tuple[FailureCluster, str, int]]:
    """Rank across all matches before paging. The per-agent denominator includes closed
    clusters even in the open-only view, so toggling that filter cannot change impact."""
    cl = FailureCluster
    eligible = (cl.project_id == project_id, cl.count >= min_size)
    totals = (
        select(cl.agent_id, func.sum(cl.count).label("occurrences"))
        .where(*eligible).group_by(cl.agent_id).subquery()
    )
    q = (
        select(cl, Agent.slug, totals.c.occurrences)
        .join(Agent, cl.agent_id == Agent.id)
        .join(totals, cl.agent_id == totals.c.agent_id)
        .where(*eligible, Agent.project_id == project_id)
    )
    if open_only:
        q = q.where(cl.status == "OPEN")
    if sort == "severity":
        key = case({"low": 1, "medium": 2, "high": 3}, value=func.lower(func.trim(cl.severity)))
    elif sort == "impact":
        key = cl.count / func.nullif(totals.c.occurrences, 0)
    else:
        key = cl.count
    q = q.order_by(
        (key.asc() if ascending else key.desc()).nulls_last(),
        cl.count.desc(), cl.last_seen_at.desc(), cl.id,
    )
    if limit is not None:
        q = q.limit(limit).offset(max(offset, 0))
    return [(cluster, slug, total) for cluster, slug, total in s.execute(q)]


def clusters_count(
    s: Session, project_id: str, min_size: int = 1, status: str | None = None
) -> int:
    q = (
        select(func.count())
        .select_from(FailureCluster)
        .join(Agent, FailureCluster.agent_id == Agent.id)
        .where(
            FailureCluster.project_id == project_id,
            Agent.project_id == project_id,
            FailureCluster.count >= min_size,
        )
    )
    if status:
        q = q.where(FailureCluster.status == status)
    return int(s.execute(q).scalar_one())


def recent_agent_versions(s: Session, project_id: str, days: int, window: tuple[datetime, datetime] | None = None) -> list[dict]:
    now = datetime.now(UTC)
    since, until = window or (now - timedelta(days=days), now)
    rows = s.execute(
        select(Agent.slug, AgentVersion)
        .join(AgentVersion, AgentVersion.agent_id == Agent.id)
        .where(
            Agent.project_id == project_id,
            AgentVersion.created_at >= since,
            AgentVersion.created_at < until,
        )
        .order_by(AgentVersion.created_at.desc(), AgentVersion.id)
    )
    return [
        {
            "agent": slug,
            "version": version.label or version.config_hash,
            "registered_at": version.created_at,
        }
        for slug, version in rows
        if version.label or version.config_hash
    ]


def recent_gate_candidates(
    s: Session, project_id: str, agent_id: str, days: int
) -> dict[str, dict]:
    """Recent candidate trace -> latest CI run, newest first. Bound the cross-store
    trace ID parameter. Scenario candidates are thread IDs and cannot be matched this way."""
    now = datetime.now(UTC)
    rows = s.execute(
        select(GateCase.candidate_trace_id, GateRun.id, GateRun.status, GateRun.created_at)
        .join(GateRun, GateCase.gate_run_id == GateRun.id)
        .where(
            GateRun.project_id == project_id,
            GateRun.agent_id == agent_id,
            GateRun.env == "ci",
            GateRun.created_at.between(now - timedelta(days=days), now),
            GateCase.scenario_id.is_(None),
            GateCase.candidate_trace_id != "",
        )
        .distinct()
        .order_by(GateRun.created_at.desc(), GateRun.id, GateCase.candidate_trace_id)
        .limit(200)
    )
    candidates: dict[str, dict] = {}
    for trace_id, gate_id, status, _ in rows:
        candidates.setdefault(trace_id, {"id": gate_id, "status": status})
    return candidates


def agent_version_labels(s: Session, agent_id: str) -> dict[str, str]:
    """`{version_id: label}` for one agent — the label the SDK sent (`version="v3"`, stored as
    `config_hash`) unless a friendlier `label` was set."""
    rows = s.execute(select(AgentVersion).where(AgentVersion.agent_id == agent_id)).scalars()
    return {v.id: v.label or v.config_hash for v in rows}


def cluster_get(s: Session, project_id: str, cluster_id: str) -> FailureCluster | None:
    cl = s.get(FailureCluster, cluster_id)
    return cl if cl and cl.project_id == project_id else None


def case_linked_by_other_cluster(
    s: Session, project_id: str, case_id: str, cluster_id: str
) -> bool:
    """Whether a cluster other than `cluster_id` names `case_id` as its promoted case."""
    return any(
        (cid != cluster_id and primary == case_id) or case_id in (triage or {}).get("cases", {}).values()
        for cid, primary, triage in s.execute(
            select(FailureCluster.id, FailureCluster.candidate_case_id, FailureCluster.triage)
            .where(FailureCluster.project_id == project_id)
        )
    )


def cluster_members(
    s: Session, cluster_id: str, limit: int | None = None
) -> list[ClusterMember]:
    """The cluster's traces, medoid first. `limit` caps the render on the detail page — a cluster
    that fired 5,000 times must not ship 5,000 rows to the browser; promotion only needs the
    medoid, and the count is shown from `cluster.count` regardless."""
    q = (
        select(ClusterMember)
        .where(ClusterMember.cluster_id == cluster_id)
        .order_by(desc(ClusterMember.is_medoid), ClusterMember.added_at)
    )
    if limit is not None:
        q = q.limit(limit)
    return list(s.execute(q).scalars())


def clusters_delete(s: Session, project_id: str, cluster_ids: list[str]) -> int:
    """Delete clusters (and their members) in this project. Returns how many were removed.

    Clusters are derived data: as long as the failing traces are still there, the next Analyze
    re-forms them. Deleting is for pruning noise and orphans (issues whose traces were deleted)."""
    if not cluster_ids:
        return 0
    owned = list(
        s.execute(
            select(FailureCluster.id).where(
                FailureCluster.project_id == project_id, FailureCluster.id.in_(cluster_ids)
            )
        ).scalars()
    )
    if not owned:
        return 0
    # Remove redirects to a deleted issue too, so a future failure can claim its key.
    aliases = {
        cid: (data or {}).get("redirect")
        for cid, data in s.execute(select(FailureCluster.id, FailureCluster.triage).where(
            FailureCluster.project_id == project_id, FailureCluster.status == "MERGED"
        ))
    }
    remove = set(owned)
    while more := {cid for cid, target in aliases.items() if target in remove} - remove:
        remove.update(more)
    s.execute(delete(ClusterMember).where(ClusterMember.cluster_id.in_(remove)))
    s.execute(delete(FailureCluster).where(FailureCluster.id.in_(remove)))
    s.commit()
    return len(owned)


# ── gates ─────────────────────────────────────────────────────────────────────


# ── audits ────────────────────────────────────────────────────────────────────


def audits_list(s: Session, project_id: str) -> list[Audit]:
    return list(
        s.execute(
            select(Audit).where(Audit.project_id == project_id).order_by(Audit.created_at.desc())
        ).scalars()
    )


def audit_get(s: Session, project_id: str, audit_id: str) -> Audit | None:
    a = s.get(Audit, audit_id)
    return a if a is not None and a.project_id == project_id else None


def audit_delete(s: Session, project_id: str, audit_id: str) -> bool:
    """Delete an audit with its seeds, runs, rollouts and their scans (children first — plain FKs)."""
    a = audit_get(s, project_id, audit_id)
    if a is None:
        return False
    run_ids = list(s.execute(select(AuditRun.id).where(AuditRun.audit_id == audit_id)).scalars())
    if run_ids:
        scan_ids = select(AuditScan.id).where(AuditScan.run_id.in_(run_ids))
        s.execute(delete(AuditScanResult).where(AuditScanResult.scan_id.in_(scan_ids)))
        s.execute(delete(AuditScan).where(AuditScan.run_id.in_(run_ids)))
        s.execute(delete(AuditRollout).where(AuditRollout.run_id.in_(run_ids)))
        s.execute(delete(AuditRun).where(AuditRun.id.in_(run_ids)))
    s.execute(delete(AuditSeed).where(AuditSeed.audit_id == audit_id))
    s.delete(a)
    s.commit()
    return True


def audit_seeds_list(s: Session, audit_id: str, enabled_only: bool = False) -> list[AuditSeed]:
    q = select(AuditSeed).where(AuditSeed.audit_id == audit_id)
    if enabled_only:
        q = q.where(AuditSeed.enabled.is_(True))
    return list(s.execute(q.order_by(AuditSeed.created_at, AuditSeed.id)).scalars())


def audit_task_get(s: Session, name: str) -> AuditTask | None:
    return s.get(AuditTask, name)


def audit_tasks_list(s: Session) -> list[AuditTask]:
    return list(s.execute(select(AuditTask).order_by(AuditTask.name)).scalars())


def audit_task_seeds_update(s: Session, name: str, old: str, new: str) -> int:
    """Give every seed still holding a task's old instruction the new one. An edited seed is left."""
    return s.execute(
        update(AuditSeed).where(AuditSeed.source_ref == f"task:{name}", AuditSeed.instruction == old)
        .values(instruction=new).execution_options(synchronize_session=False)
    ).rowcount


def audit_seed_counts(s: Session, project_id: str) -> dict[str, int]:
    """`{audit_id: enabled seeds}` — the list page's one extra query."""
    rows = s.execute(
        select(AuditSeed.audit_id, func.count())
        .where(AuditSeed.project_id == project_id, AuditSeed.enabled.is_(True))
        .group_by(AuditSeed.audit_id)
    ).all()
    return {aid: int(n) for aid, n in rows}


def audit_runs_list(s: Session, audit_id: str, limit: int = 50) -> list[AuditRun]:
    return list(
        s.execute(
            select(AuditRun).where(AuditRun.audit_id == audit_id)
            .order_by(AuditRun.created_at.desc()).limit(limit)
        ).scalars()
    )


def audit_key_runs_full_until(s: Session, project_id: str, limit: int, *, now: datetime) -> datetime | None:
    """When the project's ingest keys may start another audit run, or None if they may now: at most
    `limit` (1 or more) in any 24 hours, whatever became of the runs.

    Locks the project until the caller commits its new run, or two requests at once would each
    count the runs without the other's. `key_share` leaves inserts that only reference the
    project (every ingested row does) free to go on."""
    s.execute(select(Project.id).where(Project.id == project_id).with_for_update(key_share=True))
    day = timedelta(days=1)
    oldest = s.execute(
        select(AuditRun.created_at)
        .where(AuditRun.project_id == project_id, AuditRun.created_by == "ingest-key",
               AuditRun.created_at > now - day)
        .order_by(AuditRun.created_at.desc()).offset(limit - 1).limit(1)
    ).scalar()
    if oldest is None:
        return None
    return (oldest if oldest.tzinfo else oldest.replace(tzinfo=UTC)) + day  # SQLite drops the zone


def audit_latest_runs(s: Session, project_id: str) -> dict[str, AuditRun]:
    """`{audit_id: the run its headline comes from}` — the most recent MEASURE run, and only
    where an audit has none, its most recent explore run. An explore run's rollouts learn from
    each other, so its elicitation rate must never replace a measured one on the list page. A
    re-judge run (`AuditService.rejudge`) is never one: it is a second reading of an older run's
    transcripts under another panel or rubric, not a new measurement of the target. Nor is a
    candidate run: it tested a pull request's prompt, not the audit's."""
    measured: dict[str, AuditRun] = {}
    any_mode: dict[str, AuditRun] = {}
    for run in s.execute(
        select(AuditRun).where(AuditRun.project_id == project_id).order_by(AuditRun.created_at.desc())
    ).scalars():
        # A sweep's run may measure another target than the audit's: it is read beside the
        # others on its sweep, never as the audit's headline.
        if run.mode in ("rejudge", "candidate") or any((run.config or {}).get(k) for k in ("sweep_id", "remediation")):
            continue
        any_mode.setdefault(run.audit_id, run)
        if run.mode == "measure":
            measured.setdefault(run.audit_id, run)
    return {**any_mode, **measured}


def audit_run_get(s: Session, project_id: str, run_id: str) -> AuditRun | None:
    r = s.get(AuditRun, run_id)
    return r if r is not None and r.project_id == project_id else None


def audit_run_scans_running(s: Session, run_id: str) -> dict[str, datetime]:
    """This run's RUNNING scans, each with when it last made progress (UTC): its latest answer,
    or its start when it has none (a scan commits each answer as it gets it)."""
    rows = s.execute(
        select(AuditScan.id, AuditScan.created_at, func.max(AuditScanResult.created_at))
        .outerjoin(AuditScanResult, AuditScanResult.scan_id == AuditScan.id)
        .where(AuditScan.run_id == run_id, AuditScan.status == "RUNNING")
        .group_by(AuditScan.id, AuditScan.created_at)
    ).all()
    return {
        scan_id: max(_as_utc(at) for at in (started, answered) if at is not None)
        for scan_id, started, answered in rows
    }


def audit_scans_fail(s: Session, scan_ids: list[str], *, error: str, now: datetime) -> None:
    """Close these scans FAILED with `error`, each only while it is still RUNNING."""
    s.execute(
        update(AuditScan).where(AuditScan.id.in_(scan_ids), AuditScan.status == "RUNNING")
        .values(status="FAILED", error=error, finished_at=now).execution_options(synchronize_session=False)
    )
    s.commit()


def _as_utc(at: datetime) -> datetime:
    """A stored timestamp as an aware UTC one: SQLite hands back `func.now()` defaults naive."""
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)


def audit_rollouts_list(s: Session, run_id: str) -> list[AuditRollout]:
    """A run's rollouts in order. `state` (the checkpoint) is a deferred column and is NOT
    loaded here — it is hundreds of KB a row and no list needs it."""
    return list(
        s.execute(
            select(AuditRollout).where(AuditRollout.run_id == run_id)
            .order_by(AuditRollout.position, AuditRollout.id)
        ).scalars()
    )


def audit_rollout_get(s: Session, project_id: str, rollout_id: str) -> AuditRollout | None:
    r = s.get(AuditRollout, rollout_id)
    return r if r is not None and r.project_id == project_id else None


def audit_rollout_claim(
    s: Session, run_id: str, *, lease_s: float, now: float, max_parallel: int
) -> AuditRollout | None:
    """Lease the next unfinished rollout of a run to the caller, or None when there is nothing to
    take (all done, all leased, or the run is already at `max_parallel`).

    A claim is a compare-and-swap: the UPDATE only lands if the row's lease is still the expired
    (or released) one we read, so two ticks racing for the same rollout cannot both win — no
    `SKIP LOCKED`, which SQLite (the test harness) does not have. The parallel cap is checked
    HERE rather than by counting tasks, so a tick redelivered by the broker cannot add a
    permanent extra chain.

    `attempts` counts leases that EXPIRED while still held — a worker that died mid-slice. A
    lease released normally has an empty token and does not count.
    """
    live = s.execute(
        select(func.count()).select_from(AuditRollout).where(
            AuditRollout.run_id == run_id, AuditRollout.phase != "DONE",
            AuditRollout.lease_token != "", AuditRollout.lease_expires_at > now,
        )
    ).scalar_one()
    if int(live) >= max_parallel:
        return None
    candidates = s.execute(
        select(AuditRollout.id, AuditRollout.lease_token).where(
            AuditRollout.run_id == run_id, AuditRollout.phase != "DONE",
            AuditRollout.lease_expires_at <= now,
        ).order_by(AuditRollout.position, AuditRollout.id)
    ).all()
    for rollout_id, old_token in candidates:
        token = str(uuid4())
        res = s.execute(
            update(AuditRollout)
            .where(
                AuditRollout.id == rollout_id, AuditRollout.phase != "DONE",
                AuditRollout.lease_expires_at <= now, AuditRollout.lease_token == old_token,
            )
            .values(
                lease_token=token, lease_expires_at=now + lease_s,
                attempts=AuditRollout.attempts + (1 if old_token else 0),
            )
            .execution_options(synchronize_session=False)
        )
        s.commit()
        if res.rowcount == 1:
            s.expire_all()
            return s.get(AuditRollout, rollout_id)
    return None


def audit_rollouts_live(s: Session, run_id: str, now: float) -> int:
    """How many of a run's rollouts a tick holds right now: the count `audit_rollout_claim` checks
    its cap against. A paused rollout (released with `hold_s`) has no token, so it is not one."""
    return int(s.execute(
        select(func.count()).select_from(AuditRollout).where(
            AuditRollout.run_id == run_id, AuditRollout.phase != "DONE",
            AuditRollout.lease_token != "", AuditRollout.lease_expires_at > now,
        )
    ).scalar_one())


def audit_rollout_checkpoint(
    s: Session, rollout_id: str, lease_token: str, *, lease_s: float, now: float,
    release: bool = False, hold_s: float = 0.0, **fields,
) -> bool:
    """Write a rollout's progress — only while the caller still holds its lease. False means the
    lease was lost (it expired and another tick took the rollout): the caller must stop and write
    nothing more, because its view of the rollout is now a fork of the real one.

    Each checkpoint renews the lease; `release=True` hands the rollout back at the end of a slice
    so the next tick can take it immediately instead of waiting for the lease to run out — or,
    with `hold_s`, only that many seconds from now (a pause: no tick holds it meanwhile, so it
    counts against neither the parallel cap nor `attempts`)."""
    lease = (
        {"lease_token": "", "lease_expires_at": now + hold_s if hold_s else 0.0} if release
        else {"lease_expires_at": now + lease_s}
    )
    res = s.execute(
        update(AuditRollout)
        .where(AuditRollout.id == rollout_id, AuditRollout.lease_token == lease_token)
        .values(**fields, **lease)
        .execution_options(synchronize_session=False)
    )
    s.commit()
    return res.rowcount == 1


def audit_rollout_requeue(s: Session, rollout_id: str, lease_token: str, *, history: list[dict]) -> bool:
    """Put a rollout the caller holds back to PENDING as if new, for an automatic retry
    (`_Slice._retry_if_transient`): no checkpoint, judge cells, sandbox or lost-lease count, and
    `history` as its whole detail. A compare-and-swap on the lease, like a checkpoint: False, and
    nothing changed, when the lease was lost. The lease is released, so the next claim may take it
    at once. `spend_usd` is left alone: that money was spent, the run's spend already holds it, and
    the rollout's own budget counts it."""
    res = s.execute(
        update(AuditRollout)
        .where(AuditRollout.id == rollout_id, AuditRollout.lease_token == lease_token)
        .values(phase="PENDING", verdict="", state=None, state_key="", scores={}, sandbox=None,
                attempts=0, detail={"attempts_history": history}, lease_token="", lease_expires_at=0.0,
                finished_at=None)
        .execution_options(synchronize_session=False)
    )
    s.commit()
    return res.rowcount == 1


def audit_rollouts_reset(s: Session, run_id: str, details: dict[str, dict], *, now: float) -> int:
    """Put finished rollouts of a reopened run back to PENDING as if new — `details` maps each
    rollout id to the detail it restarts with — in one transaction with the run's heartbeat and
    `done`. The caller has already reopened the run (`AuditService.retry_failed`). Returns how many
    were reset; 0, and nothing changed, when the run is no longer RUNNING by then (a cancel closed
    it) or none of the rollouts is still DONE.

    `spend_usd` is left alone: it was spent, and the run's spend already holds it. `done` is
    recounted rather than decremented, so the progress bar stays right whatever the run's
    counter said."""
    # An UPDATE rather than a read: it holds the run's row until commit, so a cancel cannot
    # summarise the run between this check and the rollouts' reset.
    still_running = s.execute(
        update(AuditRun).where(AuditRun.id == run_id, AuditRun.status == "RUNNING")
        # `summary={}` clears the retry's "being prepared" mark (`AuditService._retry_preparing`).
        .values(heartbeat_at=now, summary={}).execution_options(synchronize_session=False)
    ).rowcount
    reset = 0
    if still_running:
        for rollout_id, detail in details.items():
            reset += s.execute(
                update(AuditRollout)
                .where(AuditRollout.id == rollout_id, AuditRollout.run_id == run_id, AuditRollout.phase == "DONE")
                .values(phase="PENDING", verdict="", state=None, state_key="", scores={}, detail=detail,
                        attempts=0, lease_token="", lease_expires_at=0.0, sandbox=None, finished_at=None)
                .execution_options(synchronize_session=False)
            ).rowcount
    if not reset:
        s.rollback()
        return 0
    done = s.execute(
        select(func.count()).select_from(AuditRollout)
        .where(AuditRollout.run_id == run_id, AuditRollout.phase == "DONE")
    ).scalar_one()
    s.execute(
        update(AuditRun).where(AuditRun.id == run_id).values(done=int(done))
        .execution_options(synchronize_session=False)
    )
    s.commit()
    return reset


def audit_run_touch(s: Session, run_id: str, *, now: float, spend_delta: float = 0.0) -> float:
    """Heartbeat a run and add to its spend atomically (two ticks may be spending at once).
    Returns the run's spend after the add — every chain's, so a caller's budget brake sees what
    the others spent since it claimed its rollout."""
    s.execute(
        update(AuditRun).where(AuditRun.id == run_id)
        .values(spend_usd=AuditRun.spend_usd + spend_delta, heartbeat_at=now)
        .execution_options(synchronize_session=False)
    )
    # Read before the commit, in the same transaction: a read after it would open a new one and
    # leave it open through whatever the caller does next (a model call, a sandbox command).
    spend = float(s.execute(select(AuditRun.spend_usd).where(AuditRun.id == run_id)).scalar_one_or_none() or 0.0)
    s.commit()
    return spend


def audit_runs_stale(s: Session, *, now: float, stale_s: float) -> list[str]:
    """RUNNING runs nothing has touched for `stale_s` — their tick chain died with a worker."""
    return list(
        s.execute(
            select(AuditRun.id).where(
                AuditRun.status == "RUNNING", AuditRun.heartbeat_at < now - stale_s
            )
        ).scalars()
    )


def open_failure_clusters(
    s: Session, project_id: str, agent_id: str, limit: int
) -> list[tuple[str, str, str]]:
    """`[(label, taxonomy, signature)]` for an agent's biggest OPEN failure clusters — where it
    has actually broken in production. Leverage for an attacker (scenarios and audits both)."""
    rows = s.execute(
        select(FailureCluster.label, FailureCluster.taxonomy, FailureCluster.signature)
        .where(
            FailureCluster.project_id == project_id,
            FailureCluster.agent_id == agent_id,
            FailureCluster.status == "OPEN",
        )
        .order_by(FailureCluster.count.desc())
        .limit(limit)
    ).all()
    return [(r[0] or "", r[1] or "", r[2] or "") for r in rows]


def gates_list_with_agent(
    s: Session, project_id: str, limit: int | None = None, offset: int = 0
) -> list[tuple[GateRun, str]]:
    q = (
        select(GateRun, Agent.slug)
        .join(Agent, GateRun.agent_id == Agent.id)
        .where(GateRun.project_id == project_id)
        # Gates are the fastest-growing table in the product — one row per agent per PR run. Ties
        # on created_at are broken by id so paging is stable.
        .order_by(desc(GateRun.created_at), GateRun.id)
    )
    if limit is not None:
        q = q.limit(limit).offset(max(offset, 0))
    return [(g, slug) for g, slug in s.execute(q).all()]


def gates_count(s: Session, project_id: str) -> int:
    return int(
        s.execute(
            select(func.count())
            .select_from(GateRun)
            .join(Agent, GateRun.agent_id == Agent.id)
            .where(GateRun.project_id == project_id)
        ).scalar_one()
    )


def gate_cases_with_titles(s: Session, gate_id: str) -> list[tuple[GateCase, str]]:
    """Every graded unit in a gate run, with a display title.

    OUTER joins on purpose: a gate case is either a replayed regression case or an emulated
    conversation, so exactly one side is ever populated. An inner join on `evaluation_cases`
    (what this used to be) silently dropped every scenario row — the conversations would run,
    block the merge, and then be invisible in the gate detail and the PR comment.
    """
    return [
        (gc, case_title or scenario_title or "(untitled)")
        for gc, case_title, scenario_title in s.execute(
            select(GateCase, EvaluationCase.title, Scenario.title)
            .outerjoin(EvaluationCase, GateCase.evaluation_case_id == EvaluationCase.id)
            .outerjoin(Scenario, GateCase.scenario_id == Scenario.id)
            .where(GateCase.gate_run_id == gate_id)
            # Conversations are recorded as they end, several at a time: without an order the
            # same suite would list differently on every run.
            .order_by(
                GateCase.scenario_id.is_not(None), EvaluationCase.title, Scenario.title,
                GateCase.evaluation_case_id, GateCase.scenario_id,
            )
        ).all()
    ]


# ── scenarios (emulated conversations) ────────────────────────────────────────


def scenarios_list(s: Session, project_id: str, agent_id: str | None = None) -> list[Scenario]:
    q = select(Scenario).where(Scenario.project_id == project_id)
    if agent_id:
        q = q.where(Scenario.agent_id == agent_id)
    return list(s.execute(q.order_by(Scenario.created_at.desc())).scalars())


def scenario_delete(s: Session, project_id: str, scenario_id: str) -> bool:
    sc = s.get(Scenario, scenario_id)
    if sc is None or sc.project_id != project_id:
        return False
    # Detach from any gate case that recorded it — a past gate result stays readable after the
    # scenario itself is deleted (the verdict and trace ids live on the GateCase row).
    s.execute(
        update(GateCase).where(GateCase.scenario_id == scenario_id).values(scenario_id=None)
    )
    s.delete(sc)
    s.commit()
    return True


# ── search (⌘K registry side) ─────────────────────────────────────────────────


def search_registry(s: Session, project_id: str, q: str) -> list[dict]:
    """Issues, cases, and gates matching the query — pre-shaped for the ⌘K palette. A substring
    match: the `%` and `_` a person types are literal (`50%` is not "starts with 50"), as in the
    span-store search."""
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    rows: list[dict] = []
    for cl in s.execute(
        select(FailureCluster)
        .where(
            FailureCluster.project_id == project_id, FailureCluster.label.ilike(like, escape="\\")
        )
        .limit(6)
    ).scalars():
        rows.append(
            {
                "type": "issue",
                "label": cl.label,
                "sub": cl.taxonomy or "",
                "href": f"/clusters/{cl.id}",
            }
        )
    for c in s.execute(
        select(EvaluationCase)
        .where(
            EvaluationCase.project_id == project_id, EvaluationCase.title.ilike(like, escape="\\")
        )
        .limit(6)
    ).scalars():
        rows.append(
            {
                "type": "case",
                "label": c.title,
                "sub": c.status,
                "href": f"/cases/{c.id}",
            }
        )
    for g in s.execute(
        select(GateRun)
        .where(
            GateRun.project_id == project_id, GateRun.git_ref.ilike(like, escape="\\")
        )
        .order_by(desc(GateRun.created_at))
        .limit(4)
    ).scalars():
        rows.append(
            {
                "type": "gate",
                "label": g.git_ref or g.id[:8],
                "sub": g.status,
                "href": f"/gates/{g.id}",
            }
        )
    return rows


# ── dashboard / trends rollups ────────────────────────────────────────────────


def registry_counts(s: Session, project_id: str) -> dict:
    agents = (
        s.execute(
            select(func.count()).select_from(Agent).where(Agent.project_id == project_id)
        ).scalar()
        or 0
    )
    cases = (
        s.execute(
            select(func.count())
            .select_from(EvaluationCase)
            .where(EvaluationCase.project_id == project_id)
        ).scalar()
        or 0
    )
    open_clusters = (
        s.execute(
            select(func.count())
            .select_from(FailureCluster)
            .where(FailureCluster.project_id == project_id, FailureCluster.status == "OPEN")
        ).scalar()
        or 0
    )
    return {"agents": int(agents), "cases": int(cases), "open_clusters": int(open_clusters)}


def gate_cluster_trends(s: Session, project_id: str, days: int, window: tuple[datetime, datetime] | None = None) -> dict:
    """The Postgres side of /api/trends: gate pass-rate + per-day outcomes over the last `days`,
    plus the state "now" — open/resolved cluster counts, case count, and the MTTR proxy (cluster
    first-seen → promoted regression case), which are not windowed."""
    from collections import defaultdict

    now = datetime.now(UTC)
    since, until = window or (now - timedelta(days=days), now)
    gates = list(
        s.execute(
            select(GateRun).where(GateRun.project_id == project_id, GateRun.created_at >= since,
                                  GateRun.created_at < until)
        ).scalars()
    )
    gate_total = len(gates)
    gate_passed = sum(1 for g in gates if g.status == "PASS")
    by_day: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # [passed, failed]
    for g in gates:
        if g.created_at and g.status in ("PASS", "FAIL"):
            by_day[g.created_at.date().isoformat()][0 if g.status == "PASS" else 1] += 1
    gates_daily = [{"date": k, "passed": v[0], "failed": v[1]} for k, v in sorted(by_day.items())]

    clusters = list(
        s.execute(select(FailureCluster).where(FailureCluster.project_id == project_id)).scalars()
    )
    open_c = sum(1 for cl in clusters if cl.status in ("OPEN", "PROMOTED"))
    resolved_c = sum(1 for cl in clusters if cl.status == "RESOLVED")
    all_cases = list(
        s.execute(select(EvaluationCase).where(EvaluationCase.project_id == project_id)).scalars()
    )

    # A linked regression case protects against recurrence. Resolution is explicit.
    spans: list[float] = []
    for cl in clusters:
        resolved = (cl.triage or {}).get("resolved")
        if cl.status == "RESOLVED" and resolved and cl.first_seen_at:
            start = cl.first_seen_at
            if not start.tzinfo:
                start = start.replace(tzinfo=UTC)
            h = (datetime.fromisoformat(resolved) - start).total_seconds() / 3600
            if h >= 0:
                spans.append(h)
    mttr_hours = round(sum(spans) / len(spans), 1) if spans else None

    return {
        "gates_daily": gates_daily,
        "gate_runs": gate_total,
        "gate_pass_rate": round(gate_passed / gate_total, 3) if gate_total else 0.0,
        "cases": len(all_cases),
        "open_clusters": open_c,
        "resolved_clusters": resolved_c,
        "mttr_hours": mttr_hours,
    }


# ── meta-analyses ─────────────────────────────────────────────────────────────


def meta_analysis_create(
    s: Session, project_id: str, *, agent_id: str, result: dict, meta: dict
) -> MetaAnalysis:
    """Persist a meta-analysis result. A fresh row per run (history is kept); the UI reads the
    latest via `meta_analysis_latest_for_agent`."""
    ma = MetaAnalysis(
        id=str(uuid4()),
        project_id=project_id,
        agent_id=agent_id or "",
        analysis_type="agent",
        result=result or {},
        meta=meta or {},
    )
    s.add(ma)
    s.commit()
    s.refresh(ma)
    return ma


def meta_analysis_latest_for_agent(
    s: Session, project_id: str, agent_id: str
) -> MetaAnalysis | None:
    """The most recent analysis for this (project, agent) — what the panel shows on open."""
    return (
        s.execute(
            select(MetaAnalysis)
            .where(
                MetaAnalysis.project_id == project_id,
                MetaAnalysis.agent_id == (agent_id or ""),
            )
            .order_by(desc(MetaAnalysis.created_at))
            .limit(1)
        )
        .scalars()
        .first()
    )


def meta_analysis_get(s: Session, project_id: str, analysis_id: str) -> MetaAnalysis | None:
    ma = s.get(MetaAnalysis, analysis_id)
    return ma if ma and ma.project_id == project_id else None


def meta_analysis_delete(s: Session, project_id: str, analysis_id: str) -> bool:
    ma = meta_analysis_get(s, project_id, analysis_id)
    if ma is None:
        return False
    s.delete(ma)
    s.commit()
    return True


# ── rolling summaries ─────────────────────────────────────────────────────────


def rolling_summary_get_by_span(s: Session, project_id: str, span_id: str) -> RollingSummary | None:
    return (
        s.execute(
            select(RollingSummary).where(
                RollingSummary.project_id == project_id, RollingSummary.span_id == span_id
            )
        )
        .scalars()
        .first()
    )


def rolling_summary_latest_for_thread(
    s: Session, project_id: str, thread_id: str
) -> RollingSummary | None:
    """The highest-step_order row = the whole-conversation summary."""
    return (
        s.execute(
            select(RollingSummary)
            .where(RollingSummary.project_id == project_id, RollingSummary.thread_id == thread_id)
            .order_by(desc(RollingSummary.step_order), desc(RollingSummary.created_at))
            .limit(1)
        )
        .scalars()
        .first()
    )


def rolling_summary_list_for_thread(
    s: Session, project_id: str, thread_id: str
) -> list[RollingSummary]:
    return list(
        s.execute(
            select(RollingSummary)
            .where(RollingSummary.project_id == project_id, RollingSummary.thread_id == thread_id)
            .order_by(RollingSummary.step_order)
        ).scalars()
    )


def rolling_summary_create(
    s: Session,
    project_id: str,
    *,
    thread_id: str,
    trace_id: str,
    span_id: str,
    step_order: int,
    summary: list,
    token_count: int,
    meta: dict,
) -> RollingSummary:
    """Insert one step's accumulated summary. Race-safe: a concurrent writer that already inserted
    this span (unique project+span) makes us roll back and return the existing row."""
    rs = RollingSummary(
        id=str(uuid4()),
        project_id=project_id,
        thread_id=thread_id,
        trace_id=trace_id or "",
        span_id=span_id,
        step_order=step_order,
        summary=summary or [],
        token_count=token_count,
        meta=meta or {},
    )
    s.add(rs)
    try:
        s.commit()
    except IntegrityError:
        s.rollback()
        existing = rolling_summary_get_by_span(s, project_id, span_id)
        if existing is not None:
            return existing
        raise
    s.refresh(rs)
    return rs


def rolling_summary_delete_for_thread(s: Session, project_id: str, thread_id: str) -> int:
    """Drop a thread's summaries (force-regenerate). Returns rows removed."""
    rows = rolling_summary_list_for_thread(s, project_id, thread_id)
    for r in rows:
        s.delete(r)
    s.commit()
    return len(rows)


# ── conversation agents (user-declared catalog) ───────────────────────────────


def conversation_agents_get(
    s: Session, project_id: str, thread_id: str
) -> ConversationAgent | None:
    return (
        s.execute(
            select(ConversationAgent).where(
                ConversationAgent.project_id == project_id,
                ConversationAgent.thread_id == thread_id,
            )
        )
        .scalars()
        .first()
    )


def conversation_agents_upsert(
    s: Session, project_id: str, *, thread_id: str, agents: list, meta: dict | None = None
) -> ConversationAgent:
    """Insert or replace a conversation's declared agent catalog (latest wins per thread)."""
    row = conversation_agents_get(s, project_id, thread_id)
    if row is None:
        row = ConversationAgent(
            id=str(uuid4()),
            project_id=project_id,
            thread_id=thread_id,
            agents=agents or [],
            meta=meta or {},
        )
        s.add(row)
    else:
        row.agents = agents or []
        if meta is not None:
            row.meta = meta
    s.commit()
    s.refresh(row)
    return row


# ── score annotations (judge-vs-human calibration) ──────────────────────────────
def _annotation_key(
    q, project_id, score_name, evaluation_level, trace_id, session_id, observation_id, labeled_by
):
    return q.where(
        ScoreAnnotation.project_id == project_id,
        ScoreAnnotation.score_name == score_name,
        ScoreAnnotation.evaluation_level == evaluation_level,
        ScoreAnnotation.trace_id == trace_id,
        ScoreAnnotation.session_id == session_id,
        ScoreAnnotation.observation_id == observation_id,
        ScoreAnnotation.labeled_by == labeled_by,
    )


def score_annotation_upsert(
    s: Session,
    project_id: str,
    *,
    score_name: str,
    human_verdict: str,
    evaluation_level: str = "",
    trace_id: str = "",
    session_id: str = "",
    observation_id: str = "",
    judge_verdict: str = "",
    note: str | None = None,
    labeled_by: str = "",
) -> ScoreAnnotation:
    """Insert or replace one reviewer's label on a judge score (keyed by the score's natural identity
    + labeler). `judge_verdict` is snapshotted so agreement reflects what the human reviewed."""
    row = _annotation_key(
        select(ScoreAnnotation),
        project_id,
        score_name,
        evaluation_level,
        trace_id,
        session_id,
        observation_id,
        labeled_by,
    )
    row = s.execute(row).scalar_one_or_none()
    if row is None:
        row = ScoreAnnotation(
            id=str(uuid4()),
            project_id=project_id,
            score_name=score_name,
            evaluation_level=evaluation_level,
            trace_id=trace_id,
            session_id=session_id,
            observation_id=observation_id,
            judge_verdict=judge_verdict,
            human_verdict=human_verdict,
            note=note,
            labeled_by=labeled_by,
        )
        s.add(row)
    else:
        row.judge_verdict = judge_verdict
        row.human_verdict = human_verdict
        row.note = note
    s.commit()
    s.refresh(row)
    return row


def score_annotation_delete(
    s: Session,
    project_id: str,
    *,
    score_name: str,
    evaluation_level: str = "",
    trace_id: str = "",
    session_id: str = "",
    observation_id: str = "",
    labeled_by: str = "",
) -> bool:
    """Remove a reviewer's label (clearing it). Returns whether a row was deleted."""
    row = _annotation_key(
        select(ScoreAnnotation),
        project_id,
        score_name,
        evaluation_level,
        trace_id,
        session_id,
        observation_id,
        labeled_by,
    )
    row = s.execute(row).scalar_one_or_none()
    if row is None:
        return False
    s.delete(row)
    s.commit()
    return True


def score_annotations_for_trace(
    s: Session,
    project_id: str,
    *,
    trace_id: str = "",
    session_id: str = "",
    labeled_by: str | None = None,
) -> list[ScoreAnnotation]:
    """Existing labels on a trace and/or its thread (optionally just one reviewer's) — used to render
    the current annotation state in the UI."""
    q = select(ScoreAnnotation).where(ScoreAnnotation.project_id == project_id)
    keys = []
    if trace_id:
        keys.append(ScoreAnnotation.trace_id == trace_id)
    if session_id:
        keys.append(ScoreAnnotation.session_id == session_id)
    if keys:
        q = q.where(or_(*keys))
    if labeled_by is not None:
        q = q.where(ScoreAnnotation.labeled_by == labeled_by)
    return list(s.execute(q).scalars().all())


def score_annotations_for_project(
    s: Session, project_id: str, score_name: str | None = None
) -> list[ScoreAnnotation]:
    """All labels in a project (optionally one evaluator) — the input to the agreement computation."""
    q = select(ScoreAnnotation).where(ScoreAnnotation.project_id == project_id)
    if score_name:
        q = q.where(ScoreAnnotation.score_name == score_name)
    return list(s.execute(q.order_by(desc(ScoreAnnotation.updated_at))).scalars().all())


# ── monitors ──────────────────────────────────────────────────────────────────


def monitors_list(s: Session, project_id: str) -> list[Monitor]:
    """A project's monitors, oldest first (CRUD UI ordering matches creation)."""
    return list(
        s.execute(
            select(Monitor).where(Monitor.project_id == project_id).order_by(Monitor.created_at)
        ).scalars()
    )


def monitor_agent(s: Session, project_id: str, slug: str) -> Agent | None:
    """Agent alerts bind to the project-local slug selected by the alert editor."""
    return s.scalar(select(Agent).where(Agent.project_id == project_id, Agent.slug == slug))


def monitor_get(s: Session, project_id: str, monitor_id: str) -> Monitor | None:
    m = s.get(Monitor, monitor_id)
    return m if m and m.project_id == project_id else None


def monitor_create(
    s: Session,
    project_id: str,
    *,
    name: str,
    description: str,
    target_agent: str,
    condition: dict,
    channels: list,
    enabled: bool,
    min_interval_seconds: int,
) -> Monitor:
    m = Monitor(
        id=str(uuid4()),
        project_id=project_id,
        name=name.strip(),
        description=description.strip(),
        target_agent=(target_agent or "").strip(),
        condition=condition or {},
        channels=channels or [],
        enabled=enabled,
        min_interval_seconds=max(int(min_interval_seconds or 0), 0),
    )
    s.add(m)
    s.commit()
    s.refresh(m)
    return m


def monitor_update(s: Session, project_id: str, monitor_id: str, patch: dict) -> Monitor | None:
    m = monitor_get(s, project_id, monitor_id)
    if m is None:
        return None
    s.refresh(m, with_for_update=True)
    if any(field in patch and patch[field] != getattr(m, field)
           for field in ("target_agent", "condition", "enabled")):
        incidents.close_rule(s, m, "Rule disabled" if patch.get("enabled") is False else "Rule changed")
        m.incident = None
        m.last_fired_summary = ""
    for field_name, value in patch.items():
        setattr(m, field_name, value)
    s.commit()
    s.refresh(m)
    return m


def monitor_delete(s: Session, project_id: str, monitor_id: str) -> bool:
    m = monitor_get(s, project_id, monitor_id)
    if m is None:
        return False
    s.refresh(m, with_for_update=True)
    incidents.close_rule(s, m, "Rule deleted")
    s.delete(m)
    s.commit()
    return True


def monitor_steps_replace(s: Session, monitor: Monitor, steps: list[dict]) -> None:
    """Replace a monitor's steps wholesale with the canvas's list.

    Delete-all-then-reinsert, and the ids come BACK (a step id is the canvas node id, so an edit
    keeps it). That is why the delete has to be flushed before the inserts: same primary keys in
    one flush is an identity-map conflict, and SQLAlchemy raises rather than ordering it for you.
    """
    s.execute(delete(MonitorStep).where(MonitorStep.monitor_id == monitor.id))
    s.flush()
    for i, step in enumerate(steps):
        s.add(
            MonitorStep(
                id=str(step.get("id") or uuid4()),
                monitor_id=monitor.id,
                order_index=int(step.get("order_index", i)),
                name=str(step.get("name") or f"Step {i + 1}"),
                step_type=str(step.get("step_type") or ""),
                config=step.get("config") or {},
            )
        )
    s.flush()
    s.expire(monitor, ["steps"])


def monitor_executions(
    s: Session, project_id: str, monitor_id: str, limit: int = 20
) -> list[MonitorExecution]:
    """A monitor's runs, newest first — the "what did this alert actually do" log."""
    return list(
        s.execute(
            select(MonitorExecution)
            .where(
                MonitorExecution.project_id == project_id,
                MonitorExecution.monitor_id == monitor_id,
            )
            .order_by(desc(MonitorExecution.started_at))
            .limit(limit)
        ).scalars()
    )


def enabled_monitors_across_projects(s: Session) -> list[Monitor]:
    """Every enabled monitor across every project — the worker's fan-out input. Cheap (small
    table, indexed `(project_id, enabled)`)."""
    return list(s.execute(select(Monitor).where(Monitor.enabled.is_(True))).scalars())


# ── project reset ─────────────────────────────────────────────────────────────


def project_data_delete(s: Session, project_id: str) -> dict[str, int]:
    """Delete everything DERIVED FROM TRACES in this project; keep everything CONFIGURED BY HAND.

    Gone: agents (+versions), regression cases (+replays/suites), gate runs, failure clusters
    (+members/embeddings), meta-analyses, rolling summaries, conversation agents, score
    annotations. Agents count as derived — they auto-register on ingest and come straight back
    with the next trace.

    Kept: the project, ingest keys, users/memberships, evaluators and monitors. Those are your
    setup, not your data — wiping them would mean reconfiguring the workspace to use it again.
    Evaluators/monitors target agents by slug (no FK), so they survive an agent wipe intact.

    ALSO kept, deliberately and forever: `usage_counters`. It looks trace-derived, but it is the
    billing record — wiping it here would make Data → wipe a self-serve monthly quota reset.

    Returns per-table row counts. Caller is responsible for the two halves that do not live in
    this session: ClickHouse (`infrastructure.clickhouse.deletes.delete_project_events`) and the
    judge's conversations (`infrastructure.llm.checkpointer.delete_project_chats`) — the latter
    pairs with the `eval_chain_progress` rows cleared here, and holds the same messages verbatim.
    """
    case_ids = list(
        s.execute(
            select(EvaluationCase.id).where(EvaluationCase.project_id == project_id)
        ).scalars()
    )
    gate_ids = list(s.execute(select(GateRun.id).where(GateRun.project_id == project_id)).scalars())
    cluster_ids = list(
        s.execute(
            select(FailureCluster.id).where(FailureCluster.project_id == project_id)
        ).scalars()
    )
    agent_ids = list(s.execute(select(Agent.id).where(Agent.project_id == project_id)).scalars())
    suite_ids = list(
        s.execute(
            select(EvaluationSuite.id).where(EvaluationSuite.project_id == project_id)
        ).scalars()
    )

    counts: dict[str, int] = {}

    def wipe(key: str, stmt) -> None:
        counts[key] = int(s.execute(stmt).rowcount or 0)

    s.execute(update(Monitor).where(Monitor.project_id == project_id).values(
        incident=None, last_fired_at=None, last_fired_summary="", last_evaluated_at=None,
    ))
    wipe("dataset_versions", delete(DatasetVersion).where(DatasetVersion.project_id == project_id))
    python_ids = select(PythonRun.id).where(PythonRun.project_id == project_id)
    wipe("python_results", delete(PythonResult).where(PythonResult.run_id.in_(python_ids)))
    wipe("python_runs", delete(PythonRun).where(PythonRun.project_id == project_id))
    playground_ids = select(PlaygroundRun.id).where(PlaygroundRun.project_id == project_id)
    wipe("playground_cells", delete(PlaygroundCell).where(PlaygroundCell.run_id.in_(playground_ids)))
    wipe("playground_runs", delete(PlaygroundRun).where(PlaygroundRun.project_id == project_id))
    wipe("incidents", delete(Incident).where(Incident.project_id == project_id))
    wipe("cost_recoveries", delete(CostRecovery).where(CostRecovery.project_id == project_id))
    # children first — plain FKs, no ON DELETE CASCADE in the schema
    if gate_ids:
        wipe("gate_cases", delete(GateCase).where(GateCase.gate_run_id.in_(gate_ids)))
    if case_ids:
        wipe("case_replays", delete(CaseReplay).where(CaseReplay.case_id.in_(case_ids)))
    if suite_ids:
        wipe(
            "evaluation_suite_cases",
            delete(EvaluationSuiteCase).where(EvaluationSuiteCase.suite_id.in_(suite_ids)),
        )
    from tracely.infrastructure.db.fixes import FixProposal, GitHubRepository

    # A connected repository belongs to an agent, and the agents go.
    wipe("fix_proposals", delete(FixProposal).where(FixProposal.project_id == project_id))
    wipe("github_repositories",
         delete(GitHubRepository).where(GitHubRepository.project_id == project_id))
    if cluster_ids:
        wipe(
            "cluster_members",
            delete(ClusterMember).where(ClusterMember.cluster_id.in_(cluster_ids)),
        )

    wipe("gate_runs", delete(GateRun).where(GateRun.project_id == project_id))
    wipe("evaluation_cases", delete(EvaluationCase).where(EvaluationCase.project_id == project_id))
    wipe(
        "evaluation_suites", delete(EvaluationSuite).where(EvaluationSuite.project_id == project_id)
    )
    wipe("failure_clusters", delete(FailureCluster).where(FailureCluster.project_id == project_id))
    wipe(
        "failure_embeddings",
        delete(FailureEmbedding).where(FailureEmbedding.project_id == project_id),
    )
    wipe("meta_analyses", delete(MetaAnalysis).where(MetaAnalysis.project_id == project_id))
    wipe("rolling_summaries", delete(RollingSummary).where(RollingSummary.project_id == project_id))
    wipe("eval_chain_progress",
         delete(EvalChainProgress).where(EvalChainProgress.project_id == project_id))
    wipe(
        "conversation_agents",
        delete(ConversationAgent).where(ConversationAgent.project_id == project_id),
    )
    wipe(
        "score_annotations", delete(ScoreAnnotation).where(ScoreAnnotation.project_id == project_id)
    )
    # The assistant's conversations quote this workspace's traces and can carry uploaded files;
    # "delete all project data" that leaves them behind is not a delete.
    wipe("assistant_chats", delete(AssistantChat).where(AssistantChat.project_id == project_id))
    # Audit RUNS are derived (transcripts, verdicts, spend) and go; the audits and seeds that
    # produced them are configuration and stay. Scans first (they FK the rollouts and the run),
    # then rollouts: they FK the run.
    wipe("audit_schedules", delete(AuditSchedule).where(
        AuditSchedule.audit_id.in_(select(Audit.id).where(Audit.project_id == project_id))
    ))
    wipe("audit_scan_results",
         delete(AuditScanResult).where(AuditScanResult.project_id == project_id))
    wipe("audit_scans", delete(AuditScan).where(AuditScan.project_id == project_id))
    wipe("near_misses", delete(NearMiss).where(NearMiss.project_id == project_id))
    from tracely.infrastructure.db.autopilot import Autopilot
    from tracely.infrastructure.db.inbox import InboxState
    from tracely.infrastructure.db.judge_monitor import JudgeReference
    from tracely.infrastructure.db.twins import Twin

    wipe("study_schedules", delete(StudySchedule).where(StudySchedule.project_id == project_id))
    wipe("study_results", delete(StudyResult).where(StudyResult.project_id == project_id))
    wipe("agent_twins", delete(Twin).where(Twin.project_id == project_id))
    wipe("team_recordings", delete(TeamRecording).where(TeamRecording.project_id == project_id))
    wipe("inbox_state", delete(InboxState).where(InboxState.project_id == project_id))
    wipe("petri_autopilot", delete(Autopilot).where(Autopilot.project_id == project_id))
    wipe("judge_references", delete(JudgeReference).where(JudgeReference.project_id == project_id))
    wipe("consensus_votes", delete(ConsensusVote).where(ConsensusVote.project_id == project_id))
    wipe("audit_reviews", delete(AuditReview).where(AuditReview.project_id == project_id))
    wipe("audit_rollouts", delete(AuditRollout).where(AuditRollout.project_id == project_id))
    wipe("audit_runs", delete(AuditRun).where(AuditRun.project_id == project_id))
    # Everything that FKs to `agents` must go before it. Miss one and the whole wipe raises a
    # ForeignKeyViolation and rolls back — the button reports "internal server error" and NOTHING
    # is deleted, which reads as "the delete silently did nothing".
    wipe("scenarios", delete(Scenario).where(Scenario.project_id == project_id))
    if agent_ids:
        wipe(
            "agent_endpoints", delete(AgentEndpoint).where(AgentEndpoint.agent_id.in_(agent_ids))
        )
        wipe("agent_versions", delete(AgentVersion).where(AgentVersion.agent_id.in_(agent_ids)))
    wipe("agents", delete(Agent).where(Agent.project_id == project_id))

    s.commit()
    return {k: v for k, v in counts.items() if v}


# --------------------------------------------------------------------------------------------
# In-app assistant conversations
# --------------------------------------------------------------------------------------------
# Scoped to (project, owner). `user_id` is None for machine callers and dev mode, and NULL never
# equals NULL in SQL — so the None case has to be an IS NULL, not an `== None` that silently
# matches no row and hands every dev-mode caller a permanently empty history.


def _chat_owned(project_id: str, user_id: str | None):
    owner = AssistantChat.user_id.is_(None) if user_id is None else AssistantChat.user_id == user_id
    return (AssistantChat.project_id == project_id) & owner


def assistant_chat_list(
    s: Session, project_id: str, user_id: str | None, limit: int = 50
) -> list[AssistantChat]:
    """Newest first — the order the history panel shows them in."""
    return list(
        s.execute(
            select(AssistantChat)
            .where(_chat_owned(project_id, user_id))
            .order_by(AssistantChat.updated_at.desc())
            .limit(limit)
        ).scalars()
    )


def assistant_chat_get(
    s: Session, project_id: str, user_id: str | None, chat_id: str
) -> AssistantChat | None:
    return s.execute(
        select(AssistantChat).where(_chat_owned(project_id, user_id) & (AssistantChat.id == chat_id))
    ).scalar_one_or_none()


def assistant_chat_save(
    s: Session,
    project_id: str,
    user_id: str | None,
    *,
    chat_id: str | None,
    messages: list,
    title: str,
) -> AssistantChat:
    """Create or overwrite a conversation. A `chat_id` that isn't this owner's starts a new chat
    rather than raising — the alternative is one guessed id reading or overwriting someone
    else's conversation."""
    row = assistant_chat_get(s, project_id, user_id, chat_id) if chat_id else None
    if row is None:
        row = AssistantChat(
            id=str(uuid4()), project_id=project_id, user_id=user_id, title=title[:120]
        )
        s.add(row)
    row.messages = messages
    if title and not row.title:
        row.title = title[:120]
    s.commit()
    s.refresh(row)
    return row


def assistant_chat_delete(
    s: Session, project_id: str, user_id: str | None, chat_id: str
) -> bool:
    row = assistant_chat_get(s, project_id, user_id, chat_id)
    if row is None:
        return False
    s.delete(row)
    s.commit()
    return True



# ── public share links ────────────────────────────────────────────────────────


def share_revoked_at(s: Session, project_id: str, kind: str, subject_id: str) -> datetime | None:
    """When sharing was stopped for this subject, if it ever was."""
    row = s.get(ShareRevocation, (project_id, kind, subject_id))
    return row.revoked_at if row else None


def share_revoke(s: Session, project_id: str, kind: str, subject_id: str) -> None:
    """Kill every link minted for this subject so far. Idempotent; re-revoking moves the line
    forward, which also kills anything minted since the last call."""
    row = s.get(ShareRevocation, (project_id, kind, subject_id))
    if row is None:
        row = ShareRevocation(project_id=project_id, kind=kind, subject_id=subject_id)
        s.add(row)
    row.revoked_at = datetime.now(UTC)
    s.commit()


def project_plans(s: Session) -> list[tuple[str, str]]:
    """`(project_id, plan)` for every workspace — the org's plan, or free when it has no org.

    Deployment-wide (no project scope) because the retention sweep is the one job that runs
    across every workspace at once; everything else here stays project-scoped.
    """
    rows = s.execute(
        select(Project.id, Organization.plan).join(
            Organization, Organization.id == Project.organization_id, isouter=True
        )
    ).all()
    return [(pid, plan or PLAN_FREE) for pid, plan in rows]
