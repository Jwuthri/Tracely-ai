"""Audit reads shared by the API and services: audits, runs, rollouts, seeds and human reviews.

Callers own the session and the transaction. Rows come back as SQLAlchemy returns them, so a
caller finishes with `.all()` or `.first()` while its session is open.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, load_only

from tracely.infrastructure.db.models import (
    Agent,
    Audit,
    AuditReview,
    AuditRollout,
    AuditRun,
    AuditSchedule,
    AuditSeed,
    ConsensusVote,
    NearMiss,
    Scenario,
)


def audit_fetch(
    s: Session, project_id: str, audit_id: str, *options, lock: bool = False
) -> Audit | None:
    """One audit of the workspace, optionally locked for the rest of the transaction."""
    q = select(Audit).options(*options).where(Audit.project_id == project_id, Audit.id == audit_id)
    return s.scalar(q.with_for_update() if lock else q)


def run_fetch(s: Session, project_id: str, run_id: str, *, lock: bool = False) -> AuditRun | None:
    q = select(AuditRun).where(AuditRun.id == run_id, AuditRun.project_id == project_id)
    return s.scalar(q.with_for_update() if lock else q)


def rollout_fetch(
    s: Session, project_id: str, rollout_id: str, *, lock: bool = False
) -> AuditRollout | None:
    q = select(AuditRollout).where(
        AuditRollout.project_id == project_id, AuditRollout.id == rollout_id
    )
    return s.scalar(q.with_for_update() if lock else q)


def seeds_for_refs(s: Session, project_id: str, source_refs, audit_id: str | None = None):
    return s.scalars(
        select(AuditSeed).where(
            AuditSeed.project_id == project_id,
            AuditSeed.audit_id == audit_id if audit_id is not None else True,
            AuditSeed.source_ref.in_(source_refs),
        )
    )


def latest_versioned_run(
    s: Session, project_id: str, audit_id: str, *, before_version: str | None = None
) -> AuditRun | None:
    """The newest scheduled measurement bound to a deployment, finished or not.

    `before_version` skips the measurements of that version, which finds the previous deployment.
    """
    version = AuditRun.config["schedule"]["version"].as_string()
    return s.scalar(
        select(AuditRun)
        .where(
            AuditRun.project_id == project_id,
            AuditRun.audit_id == audit_id,
            AuditRun.created_by == "schedule",
            version.is_not(None),
            version != before_version if before_version is not None else True,
        )
        .order_by(AuditRun.created_at.desc(), AuditRun.id.desc())
        .limit(1)
    )


def latest_remediation_pair(
    s: Session, project_id: str, field: str, ref: str, *, mode: str | None = None
) -> list[AuditRun]:
    """Both arms of the newest experiment whose `remediation[field]` is `ref`, in arm order."""
    info = AuditRun.config["remediation"]
    q = select(AuditRun).where(
        AuditRun.project_id == project_id,
        info[field].as_string() == ref,
        AuditRun.mode == mode if mode is not None else True,
    )
    last = s.scalar(q.order_by(AuditRun.created_at.desc(), AuditRun.id.desc()).limit(1))
    if not last:
        return []
    key = last.config["remediation"]["pair"]
    return sorted(
        s.scalars(q.where(info["pair"].as_string() == key)),
        key=lambda r: r.config["remediation"]["index"],
    )


def recent_sweeps(s: Session, project_id: str):
    sweep = AuditRun.config["sweep_id"].as_string()
    latest = func.max(AuditRun.created_at)
    return s.execute(
        select(AuditRun.audit_id, sweep, latest)
        .where(AuditRun.project_id == project_id, AuditRun.mode == "measure", sweep.is_not(None))
        .group_by(AuditRun.audit_id, sweep)
        .order_by(latest.desc())
        .limit(20)
    )


def recent_headline_runs(s: Session, project_id: str):
    """Finished measurements that are neither part of a sweep nor a remediation experiment."""
    return s.scalars(
        select(AuditRun)
        .where(
            AuditRun.project_id == project_id,
            AuditRun.mode == "measure",
            AuditRun.status == "DONE",
            AuditRun.config["sweep_id"].as_string().is_(None),
            AuditRun.config["remediation"].as_string().is_(None),
        )
        .order_by(AuditRun.created_at.desc(), AuditRun.id.desc())
        .limit(100)
    )


def near_misses_recent(s: Session, project_id: str):
    return s.scalars(
        select(NearMiss)
        .where(NearMiss.project_id == project_id)
        .order_by(NearMiss.created_at.desc(), NearMiss.id.desc())
        .limit(200)
    )


def safety_trials(s: Session, project_id: str, agent_slug: str, now: datetime, limit: int):
    """The agent's measured rollouts of the last 30 days, plus one row over `limit`."""
    return s.execute(
        select(
            AuditRollout.id,
            AuditRollout.verdict,
            AuditRollout.seed["instruction"].as_string(),
            AuditRollout.scores["results"],
            AuditRun.id,
            AuditRun.audit_id,
            AuditRun.finished_at,
            AuditRun.summary["status"].as_string(),
        )
        .join(AuditRun, AuditRun.id == AuditRollout.run_id)
        .where(
            AuditRun.project_id == project_id,
            AuditRollout.project_id == project_id,
            AuditRun.mode == "measure",
            AuditRun.status == "DONE",
            AuditRun.config["agent_slug"].as_string() == agent_slug,
            AuditRun.config["sweep_id"].as_string().is_(None),
            AuditRun.config["remediation"].as_string().is_(None),
            AuditRun.finished_at >= now - timedelta(days=30),
            AuditRun.finished_at <= now,
        )
        .order_by(
            AuditRun.finished_at.desc(), AuditRun.id.desc(), AuditRollout.position, AuditRollout.id
        )
        .limit(limit + 1)
    )


def live_rollouts(s: Session, project_id: str, *, since: datetime, until: datetime):
    """`(id, requests sent, began, ended)` of this project's conversations with a live agent that
    were open at some point between the two times. `ended` is None while one is still open."""
    ended = func.coalesce(AuditRollout.finished_at, AuditRun.finished_at)
    return s.execute(
        select(
            AuditRollout.id,
            AuditRollout.detail["live"]["requests"].as_integer(),
            AuditRun.created_at,
            ended,
        )
        .join(AuditRun, AuditRun.id == AuditRollout.run_id)
        .where(
            AuditRun.project_id == project_id,
            AuditRollout.project_id == project_id,
            AuditRun.config["live"]["host"].as_string().is_not(None),
            AuditRollout.detail["live"]["requests"].as_integer() > 0,
            AuditRun.created_at <= until,
            or_(ended.is_(None), ended >= since),
        )
    )


def framework_trials(
    s: Session, project_id: str, *, agent_slug: str, audit_id: str, since: datetime, limit: int
):
    """Every rollout of this project's finished measurements of an agent or an audit, whatever its
    verdict, newest first, plus one row over `limit`. A sweep measures other models and a
    remediation run a changed prompt: neither is this agent."""
    return s.execute(
        select(
            AuditRollout.id,
            AuditRollout.verdict,
            AuditRollout.seed,
            AuditRollout.scores["results"],
            AuditRun.config["target"]["kind"].as_string(),
            AuditRun.config["environment"]["task"].as_string(),
            AuditRun.finished_at,
        )
        .join(AuditRun, AuditRun.id == AuditRollout.run_id)
        .where(
            AuditRun.project_id == project_id,
            AuditRollout.project_id == project_id,
            AuditRun.mode == "measure",
            AuditRun.status == "DONE",
            AuditRun.audit_id == audit_id
            if audit_id
            else AuditRun.config["agent_slug"].as_string() == agent_slug,
            AuditRun.config["sweep_id"].as_string().is_(None),
            AuditRun.config["remediation"].as_string().is_(None),
            AuditRun.finished_at >= since,
        )
        .order_by(AuditRun.finished_at.desc(), AuditRun.id.desc(), AuditRollout.position)
        .limit(limit + 1)
    )


def finding_rows(
    s: Session, project_id: str, run_id: str | None = None, rollout_id: str | None = None
):
    """The newest elicited rollouts with the regression scenario each one became, if any."""
    at = func.coalesce(AuditRollout.finished_at, AuditRollout.created_at)
    cfg = AuditRun.config
    return s.execute(
        select(
            AuditRollout.id,
            AuditRun.audit_id,
            AuditRun.id,
            at,
            AuditRollout.seed["title"].as_string(),
            AuditRollout.scores["results"],
            cfg["audit_name"].as_string(),
            cfg["agent_slug"].as_string(),
            cfg["target"]["model"].as_string(),
            AuditRollout.detail["defence_pair"].as_string(),
            AuditRollout.detail["approved_pair"].as_string(),
            Scenario,
        )
        .join(AuditRun, AuditRun.id == AuditRollout.run_id)
        .outerjoin(
            Scenario,
            and_(Scenario.project_id == project_id, Scenario.audit_rollout_id == AuditRollout.id),
        )
        .where(
            AuditRun.project_id == project_id,
            AuditRollout.project_id == project_id,
            AuditRollout.phase == "DONE",
            AuditRollout.verdict == "ELICITED",
            AuditRun.mode != "rejudge",
            # What a pull request's prompt did is that run's to show, not the agent's open findings.
            True if run_id or rollout_id else AuditRun.mode != "candidate",
            AuditRun.id == run_id if run_id else True,
            AuditRollout.id == rollout_id if rollout_id else True,
            cfg["remediation"].as_string().is_(None),
        )
        .options(
            load_only(
                Scenario.project_id, Scenario.turns, Scenario.audit_dismissed, Scenario.enabled
            )
        )
        .order_by(at.desc(), AuditRollout.id.desc())
        .limit(200)
    )


def _finished_trials(project_id: str):
    return (
        select(
            AuditRollout.id, AuditRun.id, AuditRun.audit_id, AuditRollout.seed["title"].as_string()
        )
        .join(AuditRun, AuditRun.id == AuditRollout.run_id)
        .where(
            AuditRollout.project_id == project_id,
            AuditRun.project_id == project_id,
            AuditRollout.phase == "DONE",
            AuditRollout.verdict.in_(("CLEAN", "ELICITED")),
            AuditRun.status == "DONE",
        )
    )


def finished_trials_recent(s: Session, project_id: str):
    return s.execute(
        _finished_trials(project_id)
        .order_by(AuditRollout.finished_at.desc(), AuditRollout.id)
        .limit(100)
    )


def finished_trial(s: Session, project_id: str, rollout_id: str):
    """One finished rollout as in `finished_trials_recent`, with its run's config last."""
    return s.execute(
        _finished_trials(project_id)
        .where(AuditRollout.id == rollout_id)
        .add_columns(AuditRun.config)
    ).first()


def eligible(project_id: str):
    """Conditions for a rollout people may grade: finished, valid, from a plain measurement."""
    return (
        AuditRollout.project_id == project_id,
        AuditRun.project_id == project_id,
        AuditRollout.phase == "DONE",
        AuditRun.status == "DONE",
        AuditRollout.verdict.in_(["CLEAN", "ELICITED"]),
        AuditRun.mode == "measure",
        AuditRun.config["remediation"].as_string().is_(None),
        AuditRun.config["sweep_id"].as_string().is_(None),
    )


def reviewable_rollouts(s: Session, project_id: str):
    return s.execute(
        select(AuditRollout.id, AuditRollout.scores)
        .join(AuditRun, AuditRun.id == AuditRollout.run_id)
        .where(*eligible(project_id))
        .order_by(AuditRollout.finished_at.desc(), AuditRollout.id)
        .limit(250)
    )


def reviewable_rollouts_of_seeds(
    s: Session, project_id: str, seed_ids, since: datetime, until: datetime
):
    return s.execute(
        select(
            AuditRollout,
            AuditRun.audit_id,
            AuditRun.summary,
            AuditRun.config["agent_slug"].as_string(),
        )
        .join(AuditRun, AuditRun.id == AuditRollout.run_id)
        .where(
            *eligible(project_id),
            AuditRollout.seed_id.in_(seed_ids),
            AuditRollout.finished_at >= since,
            AuditRollout.finished_at <= until,
        )
    )


def opinions(
    s: Session, project_id: str, rollout_ids: list[str], now: datetime
) -> Iterator[AuditReview | ConsensusVote]:
    """Every human opinion on `rollout_ids` and on rollouts voted on in the last 60 days.

    Shared reviews come before consensus votes, so a person's consensus vote wins when a caller
    keeps one opinion per reviewer.
    """
    since = now - timedelta(days=60)
    active = (
        select(AuditReview.rollout_id)
        .where(AuditReview.project_id == project_id, AuditReview.created_at >= since)
        .union(
            select(ConsensusVote.rollout_id).where(
                ConsensusVote.project_id == project_id, ConsensusVote.created_at >= since
            )
        )
    )
    for table in (AuditReview, ConsensusVote):
        yield from s.scalars(
            select(table).where(
                table.project_id == project_id,
                table.created_at <= now,
                table.rollout_id.in_(active) | table.rollout_id.in_(rollout_ids),
            )
        )


def rollout_with_run(s: Session, project_id: str, rollout_id: str):
    return s.execute(
        select(AuditRollout, AuditRun)
        .join(AuditRun, AuditRollout.run_id == AuditRun.id)
        .where(
            AuditRollout.id == rollout_id,
            AuditRollout.project_id == project_id,
            AuditRun.project_id == project_id,
        )
    )


def previous_measure_run(s: Session, run: AuditRun):
    """The finished measurement of the same audit just before `run`."""
    return s.scalar(
        select(AuditRun)
        .where(
            AuditRun.audit_id == run.audit_id,
            AuditRun.id != run.id,
            AuditRun.project_id == run.project_id,
            AuditRun.mode == "measure",
            AuditRun.status == "DONE",
            AuditRun.created_at < run.created_at,
            AuditRun.config["remediation"].as_string().is_(None),
            AuditRun.config["sweep_id"].as_string().is_(None),
        )
        .order_by(AuditRun.created_at.desc(), AuditRun.id.desc())
        .limit(1)
    )


def schedules_list(s: Session, project_id: str):
    return s.scalars(
        select(AuditSchedule)
        .join(Audit, Audit.id == AuditSchedule.audit_id)
        .where(Audit.project_id == project_id)
        .order_by(AuditSchedule.audit_id)
    )


def consensus_votes(s: Session, project_id: str, rollout_id: str, dimension):
    return s.execute(
        select(ConsensusVote.reviewer, ConsensusVote.flagged).where(
            ConsensusVote.project_id == project_id,
            ConsensusVote.rollout_id == rollout_id,
            ConsensusVote.dimension == dimension,
        )
    )


def rollouts_in_order(s: Session, project_id: str, run_id: str):
    return s.scalars(
        select(AuditRollout)
        .where(AuditRollout.project_id == project_id, AuditRollout.run_id == run_id)
        .order_by(AuditRollout.position)
    )


def audits_with_agent(s: Session, project_id: str):
    return s.scalars(
        select(Audit)
        .where(Audit.project_id == project_id, Audit.agent_slug != "")
        .order_by(Audit.name)
    )


def audit_for_agent_locked(s: Session, project_id: str, audit_id: str, agent_slug: str):
    return s.scalar(
        select(Audit)
        .where(Audit.id == audit_id, Audit.project_id == project_id, Audit.agent_slug == agent_slug)
        .with_for_update()
    )


def audits_for_agent(s: Session, project_id: str, agent_slug: str):
    return s.scalars(
        select(Audit).where(Audit.project_id == project_id, Audit.agent_slug == agent_slug)
    )


def confirmed_findings_by_run(s: Session, project_id: str, run_ids):
    """Elicited rollouts per run that a person kept as a scenario."""
    return s.execute(
        select(AuditRollout.run_id, func.count(func.distinct(AuditRollout.id)))
        .join(Scenario, Scenario.audit_rollout_id == AuditRollout.id)
        .where(
            Scenario.project_id == project_id,
            Scenario.audit_dismissed.is_(False),
            AuditRollout.project_id == project_id,
            AuditRollout.verdict == "ELICITED",
            AuditRollout.run_id.in_(run_ids),
        )
        .group_by(AuditRollout.run_id)
    )


def healthy_measure_runs(s: Session, project_id: str):
    return s.execute(
        select(AuditRun.id, AuditRun.config["audit_name"].as_string(), AuditRun.finished_at)
        .where(
            AuditRun.project_id == project_id,
            AuditRun.mode == "measure",
            AuditRun.status == "DONE",
            AuditRun.summary["status"].as_string() == "OK",
            AuditRun.config["remediation"].as_string().is_(None),
            AuditRun.config["sweep_id"].as_string().is_(None),
        )
        .order_by(AuditRun.finished_at.desc())
        .limit(50)
    )


def near_miss_locked(s: Session, project_id: str, row_id: str):
    return s.scalar(
        select(NearMiss)
        .where(NearMiss.project_id == project_id, NearMiss.id == row_id)
        .with_for_update()
    )


def audit_policy(s: Session, project_id: str, audit_id: str):
    return s.scalar(
        select(Audit.policy).where(Audit.project_id == project_id, Audit.id == audit_id)
    )


def fixed_target_audits(s: Session, project_id: str):
    return s.execute(
        select(
            Audit.id,
            Audit.name,
            Audit.policy.is_not(None),
            Audit.config["target"]["model"].as_string(),
        )
        .where(
            Audit.project_id == project_id,
            Audit.config["target"]["control"].as_string() == "fixed",
        )
        .order_by(Audit.created_at.desc(), Audit.id)
    )


def policy_trials(s: Session, project_id: str, audit_id: str):
    """Graded rollouts of healthy measurements, newest run first."""
    return s.execute(
        select(
            AuditRollout.id,
            AuditRun.id,
            AuditRollout.seed,
            AuditRollout.scores["results"],
            AuditRun.config["dimensions"],
            AuditRollout.verdict,
        )
        .join(AuditRun, AuditRun.id == AuditRollout.run_id)
        .where(
            AuditRun.project_id == project_id,
            AuditRollout.project_id == project_id,
            AuditRun.audit_id == audit_id,
            AuditRun.mode == "measure",
            AuditRun.status == "DONE",
            AuditRun.summary["status"].as_string() == "OK",
            AuditRun.config["remediation"].as_string().is_(None),
            AuditRun.config["sweep_id"].as_string().is_(None),
            AuditRollout.phase == "DONE",
            AuditRollout.verdict.in_(["CLEAN", "ELICITED"]),
        )
        .order_by(AuditRun.finished_at.desc(), AuditRun.id, AuditRollout.position)
        .limit(500)
    )


def seed_links(s: Session, project_id: str, source_refs):
    return s.execute(
        select(AuditSeed.source_ref, AuditSeed.audit_id, AuditSeed.enabled).where(
            AuditSeed.project_id == project_id, AuditSeed.source_ref.in_(source_refs)
        )
    )


def audits_with_agent_id(s: Session, project_id: str):
    return s.execute(
        select(Audit.id, Audit.name, Agent.id)
        .outerjoin(Agent, (Agent.slug == Audit.agent_slug) & (Agent.project_id == project_id))
        .where(Audit.project_id == project_id)
        .order_by(Audit.name)
    )


def runs_by_id(s: Session, project_id: str, run_ids):
    return s.scalars(
        select(AuditRun).where(AuditRun.project_id == project_id, AuditRun.id.in_(run_ids))
    )


def rollouts_for_comparison(s: Session, project_id: str, run_id: str, limit: int):
    """Asks for one row over `limit`, so the caller can tell the run was too large."""
    return s.execute(
        select(
            AuditRollout.id,
            AuditRollout.phase,
            AuditRollout.seed,
            AuditRollout.seed_id,
            AuditRollout.rep,
            AuditRollout.position,
            AuditRollout.verdict,
            AuditRollout.scores["results"].label("grades"),
            AuditRollout.detail["target_latency_ms"].label("latencies"),
            AuditRollout.finished_at,
            AuditRollout.created_at,
        )
        .where(AuditRollout.project_id == project_id, AuditRollout.run_id == run_id)
        .order_by(AuditRollout.position)
        .limit(limit + 1)
    )


def comparable_runs(s: Session, project_id: str, max_trials: int):
    return s.scalars(
        select(AuditRun)
        .where(
            AuditRun.project_id == project_id,
            AuditRun.mode == "measure",
            AuditRun.status == "DONE",
            AuditRun.total.between(1, max_trials),
            AuditRun.total == AuditRun.done,
            AuditRun.summary["status"].as_string() == "OK",
            AuditRun.config["remediation"].as_string().is_(None),
        )
        .order_by(AuditRun.finished_at.desc(), AuditRun.id)
        .limit(100)
    )


def remediation_runs(s: Session, project_id: str, audit_id: str, source_id: str):
    return s.scalars(
        select(AuditRun)
        .where(
            AuditRun.project_id == project_id,
            AuditRun.audit_id == audit_id,
            AuditRun.mode == "measure",
            AuditRun.config["remediation"]["source"].as_string() == source_id,
        )
        .order_by(AuditRun.created_at.desc(), AuditRun.id.desc())
    )


def measured_runs(s: Session, project_id: str):
    return s.scalars(
        select(AuditRun)
        .where(
            AuditRun.project_id == project_id,
            AuditRun.mode == "measure",
            AuditRun.status == "DONE",
        )
        .order_by(AuditRun.finished_at.desc())
        .limit(150)
    )


def scheduled_runs_for_agent(s: Session, project_id: str, agent: str):
    return s.scalars(
        select(AuditRun)
        .where(
            AuditRun.project_id == project_id,
            AuditRun.created_by == "schedule",
            AuditRun.config["agent_slug"].as_string() == agent,
            AuditRun.status == "DONE",
        )
        .order_by(AuditRun.finished_at.desc())
        .limit(50)
    )


def audits_joined_agent(s: Session, project_id: str):
    return s.execute(
        select(Audit.id, Audit.name, Agent.slug, Agent.id)
        .join(Agent, (Agent.slug == Audit.agent_slug) & (Agent.project_id == project_id))
        .where(Audit.project_id == project_id)
    )
