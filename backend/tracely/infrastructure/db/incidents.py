"""Incident persistence. The monitor and its incident transition commit together."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from tracely.domain.monitoring.conditions import EVENT_TYPES
from tracely.infrastructure.db.models import Incident, Monitor, OrgMembership, Project, User


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _entry(row: Incident, now: datetime, label: str, actor: str = "", **extra) -> None:
    # Keep the opening evidence even after a long sequence of manual edits.
    events = row.timeline or []
    row.timeline = [
        *events[:1], *events[1:][-98:],
        {"at": now.isoformat(), "label": label, "actor": actor, **extra},
    ]


def _close(row: Incident, now: datetime, label: str, actor: str = "", **extra) -> None:
    row.resolved_at = now
    row.snoozed_until = None
    _entry(row, now, label, actor, **extra)


def close_rule(s: Session, monitor: Monitor, reason: str) -> None:
    rows = s.scalars(select(Incident).where(
        Incident.project_id == monitor.project_id, Incident.monitor_id == monitor.id,
        Incident.resolved_at.is_(None),
    ).with_for_update())
    for row in rows:
        _close(row, datetime.now(UTC), reason)


def observe(
    s: Session, monitor: Monitor, now: datetime, *, agent: str, summary: str, evidence: str,
    firing: bool, opened_at: str | None = None,
) -> bool:
    """Caller holds the rule lock. Return whether repeat notifications are snoozed."""
    row = s.scalar(select(Incident).where(
        Incident.project_id == monitor.project_id, Incident.monitor_id == monitor.id,
        Incident.agent == agent, Incident.resolved_at.is_(None),
    ).with_for_update())
    if not firing:
        if row:
            _close(row, now, "Recovered", detail=summary[:500])
        return False
    if row is None:
        trigger = monitor.condition["type"]
        opened = _utc(datetime.fromisoformat(opened_at)) if opened_at else now
        row = Incident(
            id=str(uuid4()), project_id=monitor.project_id, monitor_id=monitor.id,
            name=monitor.name, trigger=trigger, agent=agent, opened_at=opened,
            severity="high" if trigger in {"agent_inactive", "failure_spike", "gate_failed"}
            else "medium",
        )
        _entry(row, opened, "Opened", detail=summary[:500])
        s.add(row)
    else:
        row.observations += 1
    row.last_seen_at = now
    row.summary = summary[:500]
    row.evidence = evidence if evidence.startswith(("/gates/", "/traces/", "/traces?",
                                                      "/clusters/", "/settings/ingestion",
                                                      "/trends?")) else ""
    return bool(row.snoozed_until and _utc(row.snoozed_until) > now)


def _members(s: Session, project: str) -> dict[str, str]:
    members = s.scalars(
        select(User).join(OrgMembership, User.id == OrgMembership.user_id)
        .join(Project, Project.organization_id == OrgMembership.organization_id)
        .where(Project.id == project, User.is_active.is_(True))
        .order_by(User.display_name, User.email)
    )
    return {u.id: u.display_name or u.email or "Member " + u.id[:8] for u in members}


def triage(
    s: Session, project: str, actor: str | None, incident_id: str, action: str, value: str,
    now: datetime,
) -> None:
    row = s.scalar(select(Incident).where(
        Incident.project_id == project, Incident.id == incident_id,
    ).with_for_update())
    if not row:
        raise LookupError("Incident not found")
    if row.resolved_at:
        raise ValueError("Incident already resolved. Refresh the inbox.")
    who = actor or "local"
    if action == "acknowledge":
        if not row.acknowledged_at:
            row.acknowledged_at = now
            _entry(row, now, "Acknowledged", who)
    elif action == "assign":
        if value and value not in _members(s, project):
            raise ValueError("Select a current member of this workspace.")
        if row.assignee != (value or None):
            row.assignee = value or None
            _entry(row, now, "Assigned" if value else "Unassigned", who, to=value)
    elif action == "severity" and value in {"high", "medium", "low"}:
        if row.severity != value:
            row.severity = value
            _entry(row, now, f"Severity changed to {value}", who)
    elif action == "snooze" and value in {"0", "1", "4", "24"}:
        hours = int(value)
        row.snoozed_until = now + timedelta(hours=hours) if hours else None
        _entry(row, now, f"Snoozed for {hours}h" if hours else "Unsnoozed", who)
    elif action == "resolve" and row.trigger in EVENT_TYPES:
        _close(row, now, "Resolved", who)
    else:
        raise ValueError("Action unavailable for this incident.")


def inbox(
    s: Session, project: str, now: datetime, view: str, offset: int, limit: int,
    *, compact: bool = False,
) -> dict:
    status = case(
        (Incident.resolved_at.is_not(None), "resolved"),
        (Incident.snoozed_until > now, "snoozed"),
        (Incident.acknowledged_at.is_not(None), "acknowledged"),
        else_="open",
    )
    scope = Incident.project_id == project
    active = Incident.resolved_at.is_(None)
    visible = or_(Incident.snoozed_until.is_(None), Incident.snoozed_until <= now)
    counts = dict.fromkeys(["open", "acknowledged", "snoozed", "resolved"], 0)
    if compact:
        counts["open"] = s.scalar(select(func.count(Incident.id)).where(
            scope, active, visible, Incident.acknowledged_at.is_(None),
        ))
    else:
        counts.update(s.execute(select(status, func.count()).where(scope).group_by(status)).all())
    priority = case((Incident.severity == "high", 1), (Incident.severity == "medium", 2), else_=3)
    ordering = ((Incident.resolved_at.desc(),) if view == "resolved" else
                (Incident.snoozed_until,) if view == "snoozed" else
                (priority, Incident.opened_at.desc()))
    rows = s.scalars(
        select(Incident).where(scope, status == view)
        .order_by(*ordering, Incident.id).offset(offset).limit(limit)
    )
    items = []
    for row in rows:
        item = dict(
            id=row.id, name=row.name, agent=row.agent, severity=row.severity,
            opened_at=_utc(row.opened_at).isoformat(),
        )
        if not compact:
            item.update(
                monitor_id=row.monitor_id, summary=row.summary, evidence=row.evidence,
                assignee=row.assignee, timeline=row.timeline, trigger=row.trigger,
                observations=row.observations,
                last_seen_at=_utc(row.last_seen_at).isoformat(),
                manual_resolution=row.trigger in EVENT_TYPES,
                acknowledged=bool(row.acknowledged_at),
                resolved_at=_utc(row.resolved_at).isoformat() if row.resolved_at else None,
                snoozed_until=_utc(row.snoozed_until).isoformat() if view == "snoozed" else None,
            )
        items.append(item)
    return dict(project_id=project, items=items, counts=counts, now=now.isoformat(),
                members={} if compact else _members(s, project))


def recent_for_agent(s: Session, project_id: str, agent: str, now: datetime):
    """Incidents the agent saw in the last 30 days, newest first."""
    return s.scalars(
select(Incident)
        .where(
            Incident.project_id == project_id,
            Incident.agent == agent,
            Incident.last_seen_at >= now - timedelta(days=30),
            Incident.last_seen_at <= now,
        )
        .order_by(Incident.last_seen_at.desc())
        .limit(12)
    )


def open_summaries(s: Session, project_id: str):
    return s.execute(
select(Incident.id, Incident.name, Incident.trigger, Incident.summary)
            .where(Incident.project_id == project_id, Incident.resolved_at.is_(None))
            .order_by(Incident.last_seen_at.desc(), Incident.id)
            .limit(10)
    )
