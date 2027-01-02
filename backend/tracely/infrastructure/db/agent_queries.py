"""Reads of agents and what hangs off them: versions, twins, scenarios, cases and gates."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, load_only

from tracely.infrastructure.db.models import (
    Agent,
    AgentEndpoint,
    AgentVersion,
    Audit,
    EvaluationCase,
    GateCase,
    GateRun,
    Incident,
    OrgMembership,
    Project,
    Scenario,
    User,
)
from tracely.infrastructure.db.twins import Twin


def agent_id_by_slug(s: Session, project_id: str, slug: str) -> str | None:
    return s.scalar(select(Agent.id).where(Agent.project_id == project_id, Agent.slug == slug))


def agent_ids_and_slugs(s: Session, project_id: str):
    return s.execute(select(Agent.id, Agent.slug).where(Agent.project_id == project_id))


def latest_gate(
    s: Session, project_id: str, agent_id: str, git_ref: str | None = None
) -> GateRun | None:
    """The agent's newest gate run, at one exact commit when `git_ref` is given."""
    return s.scalar(
        select(GateRun)
        .where(
            GateRun.project_id == project_id,
            GateRun.agent_id == agent_id,
            GateRun.git_ref == git_ref if git_ref is not None else True,
        )
        .order_by(GateRun.created_at.desc(), GateRun.id.desc())
        .limit(1)
    )


def agents_by_open_incidents(s: Session, project_id: str):
    counts = (
        select(Incident.agent, func.count().label("active"))
        .where(Incident.project_id == project_id, Incident.resolved_at.is_(None))
        .group_by(Incident.agent)
        .subquery()
    )
    active = func.coalesce(counts.c.active, 0)
    return s.execute(
        select(Agent.slug, active)
        .outerjoin(counts, counts.c.agent == Agent.slug)
        .where(Agent.project_id == project_id)
        .order_by(active.desc(), Agent.slug)
    )


def twin_for_agent(s: Session, project_id: str, aid):
    return s.scalar(select(Twin).where(Twin.project_id == project_id, Twin.agent_id == aid))


def covered_findings_count(s: Session, project_id: str, agent_id: str, rollout_ids):
    """Enabled regression scenarios that came from these flagged rollouts."""
    return s.scalar(
        select(func.count())
        .select_from(Scenario)
        .where(
            Scenario.project_id == project_id,
            Scenario.agent_id == agent_id,
            Scenario.enabled.is_(True),
            Scenario.audit_dismissed.is_(False),
            Scenario.audit_rollout_id.in_(rollout_ids),
        )
    )


def scenario_for_rollout(s: Session, project_id: str, rollout_id: str):
    return s.scalar(
        select(Scenario).where(
            Scenario.project_id == project_id, Scenario.audit_rollout_id == rollout_id
        )
    )


def endpoint_for_slug(s: Session, project_id: str, slug: str) -> AgentEndpoint | None:
    """The endpoint registered for this project's agent. Both rows must be the project's."""
    return s.scalar(
        select(AgentEndpoint)
        .join(Agent, Agent.id == AgentEndpoint.agent_id)
        .where(
            Agent.project_id == project_id,
            AgentEndpoint.project_id == project_id,
            Agent.slug == slug,
        )
    )


def agents_with_endpoint(s: Session, project_id: str):
    """Agents by slug, each with its endpoint's agent id (None when unconfigured)."""
    return s.execute(
        select(Agent, AgentEndpoint.agent_id)
        .outerjoin(
            AgentEndpoint,
            (AgentEndpoint.agent_id == Agent.id) & (AgentEndpoint.project_id == project_id),
        )
        .where(Agent.project_id == project_id)
        .order_by(Agent.slug)
    )


def scenario_gate_history(s: Session, project_id: str, scenario_ids):
    """Finished gate results of these scenarios, never mixing agents or workspaces."""
    return s.execute(
        select(GateCase, GateRun)
        .join(GateRun, GateRun.id == GateCase.gate_run_id)
        .join(Scenario, Scenario.id == GateCase.scenario_id)
        .where(
            GateCase.scenario_id.in_(scenario_ids),
            Scenario.project_id == project_id,
            GateRun.project_id == project_id,
            GateRun.agent_id == Scenario.agent_id,
            GateRun.finished_at.is_not(None),
        )
        .options(
            load_only(
                GateCase.verdict, GateCase.detail, GateCase.candidate_trace_id, GateCase.scenario_id
            ),
            load_only(GateRun.git_ref),
        )
        .order_by(GateRun.created_at.desc(), GateRun.id.desc())
    )


def active_members(s: Session, project_id: str):
    return s.execute(
        select(User.id, User.display_name, User.email)
        .join(OrgMembership, OrgMembership.user_id == User.id)
        .join(Project, Project.organization_id == OrgMembership.organization_id)
        .where(Project.id == project_id, User.is_active.is_(True))
        .order_by(User.display_name, User.email)
    )


def latest_scenario_gate(s: Session, project_id: str, scenario_id: str, agent_id: str):
    return s.execute(
        select(GateCase, GateRun)
        .join(GateRun, GateCase.gate_run_id == GateRun.id)
        .where(
            GateCase.scenario_id == scenario_id,
            GateRun.project_id == project_id,
            GateRun.agent_id == agent_id,
            GateRun.finished_at.is_not(None),
        )
        .order_by(GateRun.created_at.desc(), GateRun.id.desc())
        .limit(1)
    )


def promoted_cases(s: Session, project_id: str, agent_id: str):
    return s.scalars(
        select(EvaluationCase).where(
            EvaluationCase.project_id == project_id,
            EvaluationCase.agent_id == agent_id,
            EvaluationCase.status == "PROMOTED",
        )
    )


def gate_cases(s: Session, gate_id: str):
    return s.scalars(select(GateCase).where(GateCase.gate_run_id == gate_id))


def agent_for_audit(s: Session, project_id: str, slug: str, audit_id: str):
    return s.scalar(
        select(Agent)
        .join(Audit, Audit.agent_slug == Agent.slug)
        .where(
            Agent.project_id == project_id,
            Agent.slug == slug,
            Audit.project_id == project_id,
            Audit.id == audit_id,
        )
    )


def agent_versions(s: Session, agent_id: str, version_ids):
    return s.scalars(
        select(AgentVersion).where(
            AgentVersion.agent_id == agent_id, AgentVersion.id.in_(version_ids)
        )
    )


def scenario_id_for_agent(s: Session, project_id: str, agent_id: str, scenario_id: str):
    return s.scalar(
        select(Scenario.id).where(
            Scenario.project_id == project_id,
            Scenario.agent_id == agent_id,
            Scenario.id == scenario_id,
        )
    )


async def agent_slugs(s: AsyncSession, project_id: str, agent_ids):
    return await s.execute(
        select(Agent.id, Agent.slug).where(Agent.project_id == project_id, Agent.id.in_(agent_ids))
    )


def cases_for_traces(s: Session, project_id: str, trace_ids):
    return s.execute(
        select(
            EvaluationCase.source_trace_id,
            EvaluationCase.id,
            EvaluationCase.status,
            EvaluationCase.agent_id,
        ).where(
            EvaluationCase.project_id == project_id,
            EvaluationCase.source_trace_id.in_(trace_ids),
        )
    )


def agent_locked(s: Session, project_id: str, agent_id: str):
    return s.scalar(
        select(Agent).where(Agent.id == agent_id, Agent.project_id == project_id).with_for_update()
    )


def version_hashes(s: Session, project_id: str, version_ids):
    return s.execute(
        select(Agent.slug, AgentVersion.id, AgentVersion.config_hash)
        .join(Agent, Agent.id == AgentVersion.agent_id)
        .where(
            Agent.project_id == project_id,
            AgentVersion.id.in_(version_ids),
        )
    )


async def versions_with_agent(s: AsyncSession, project_id: str, version_ids):
    return await s.execute(
        select(Agent.id, Agent.slug, AgentVersion)
        .join(AgentVersion, Agent.id == AgentVersion.agent_id)
        .where(Agent.project_id == project_id, AgentVersion.id.in_(version_ids))
    )


def enabled_scenarios(s: Session, project_id: str, agent_slug: str):
    return s.scalars(
        select(Scenario)
        .join(Agent, Agent.id == Scenario.agent_id)
        .where(
            Agent.project_id == project_id,
            Agent.slug == agent_slug,
            Scenario.project_id == project_id,
            Scenario.enabled.is_(True),
            Scenario.audit_dismissed.is_(False),
        )
        .order_by(Scenario.id)
        .limit(51)
    )


async def versions_of_agents(s: AsyncSession, agent_ids, version_ids):
    return await s.scalars(
        select(AgentVersion).where(
            AgentVersion.agent_id.in_(agent_ids), AgentVersion.id.in_(version_ids)
        )
    )


def recent_activity(s: Session, project_id: str, agent_id: str, since, now):
    """Bound each stream independently. Do not load case payloads or gate warnings."""
    gates = s.execute(
        select(GateRun.finished_at, GateRun.id, GateRun.status, GateRun.git_ref)
        .where(
            GateRun.project_id == project_id, GateRun.agent_id == agent_id,
            GateRun.finished_at.between(since, now),
        )
        .order_by(GateRun.finished_at.desc(), GateRun.id.desc()).limit(12)
    ).all()
    scenarios = s.execute(
        select(Scenario.created_at, Scenario.id, Scenario.title)
        .where(
            Scenario.project_id == project_id, Scenario.agent_id == agent_id,
            Scenario.created_at.between(since, now),
        )
        .order_by(Scenario.created_at.desc(), Scenario.id.desc()).limit(12)
    ).all()
    versions = s.execute(
        select(AgentVersion.created_at, AgentVersion.label, AgentVersion.git_sha)
        .join(Agent, Agent.id == AgentVersion.agent_id)
        .where(
            Agent.project_id == project_id, Agent.id == agent_id,
            AgentVersion.created_at.between(since, now),
        )
        .order_by(AgentVersion.created_at.desc(), AgentVersion.id.desc()).limit(12)
    ).all()
    return gates, scenarios, versions
