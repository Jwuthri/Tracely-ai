"""Prioritized, project-scoped Home feed. Edits only affect inbox metadata."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from tracely.api.auth import require_user
from tracely.api.routers import audit_inbox, judge_monitor
from tracely.auth import Principal
from tracely.domain.digests import digest
from tracely.infrastructure.db.agent_queries import active_members
from tracely.infrastructure.db.autopilot import Autopilot
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.inbox import InboxState
from tracely.infrastructure.db.models import Agent, GateRun, Incident

router = APIRouter(prefix="/api/inbox")


def utc(at):
    return at.astimezone(UTC) if at.tzinfo else at.replace(tzinfo=UTC)


def drift(records):
    # Match Judge Monitoring: two consecutive 30-day windows with >=10 votes each.
    by_model = defaultdict(list)
    for r in records:
        if r["period"] in (0, 1):
            for model, vote in r["panel"].items():
                by_model[model].append((r["period"], vote == r["truth"], r["day"], r["trial"]))
    for model, votes in by_model.items():
        counts = [[v[1] for v in votes if v[0] == i] for i in range(2)]
        if min(map(len, counts)) < 10:
            continue
        current, previous = [sum(v) / len(v) for v in counts]
        drop = round(100 * (previous - current), 6)
        if drop >= 10:
            day = max(v[2] for v in votes)
            yield (
                model,
                drop,
                datetime.fromisoformat(day).replace(tzinfo=UTC),
                digest(str(sorted(votes))),
            )


def collect(s, project, now):
    items = {}

    def add(key, kind, title, detail, agent, at, priority, action, href):
        uid = digest(project, key)
        items.setdefault(
            uid,
            dict(
                id=uid,
                kind=kind,
                title=title,
                detail=detail,
                agent=agent,
                at=utc(at),
                priority=priority,
                action=action,
                href=href,
            ),
        )

    # A gate can also have a monitoring incident. Use one entry for that run.
    seen = set()
    runs = s.execute(
        select(GateRun, Agent.slug)
        .join(Agent, Agent.id == GateRun.agent_id)
        .where(
            GateRun.project_id == project,
            Agent.project_id == project,
            GateRun.finished_at.is_not(None),
        )
        .order_by(GateRun.finished_at.desc(), GateRun.id.desc())
        .limit(100)
    )
    for run, slug in runs:
        scope = (run.agent_id, run.env, run.git_ref)
        if scope in seen:
            continue
        seen.add(scope)
        if run.status in ("FAIL", "NO_COVERAGE", "INCONCLUSIVE"):
            path = "/gates/" + quote(run.id, safe="")
            add(
                path,
                "Regression",
                "Release check blocked",
                f"{run.git_ref or run.env} · {run.status} · {run.failed} failed",
                slug,
                run.finished_at,
                "high",
                "Review gate",
                path,
            )

    incidents = s.scalars(
        select(Incident)
        .where(
            Incident.project_id == project,
            Incident.resolved_at.is_(None),
            (Incident.snoozed_until.is_(None) | (Incident.snoozed_until <= now)),
        )
        .order_by(Incident.last_seen_at.desc(), Incident.id.desc())
        .limit(100)
    )
    for row in incidents:
        cost = row.trigger in ("cost_spike", "budget_warning")
        key = (
            row.evidence
            if row.trigger == "gate_failed" and row.evidence.startswith("/gates/")
            else "incident:" + row.id
        )
        add(
            key,
            "Cost" if cost else "Incident",
            row.name,
            row.summary,
            row.agent,
            row.last_seen_at,
            row.severity.lower(),
            "Review costs" if cost else "Investigate",
            "/trends?view=costs" if cost else "/incidents",
        )

    findings = defaultdict(list)
    for item in audit_inbox.inbox(s, project):
        if item["status"] not in ("Fixed", "Dismissed"):
            findings[item["run"]].append(item)
    for run, group in findings.items():
        latest = group[0]
        regression = any(i["status"] == "Regressed" for i in group)
        key = digest("audit", run, *(i["id"] + ":" + i["status"] for i in group))
        add(
            key,
            "Regression" if regression else "Audit",
            latest["name"],
            f"{len(group)} open finding{'s' if len(group) != 1 else ''} in this audit run",
            latest["agent"],
            latest["at"],
            "high" if regression else "medium",
            "Review findings",
            "/findings?run=" + quote(run, safe=""),
        )

    snapshot, _ = judge_monitor.live(s, project, now)
    for model, drop, stamp, fingerprint in drift(snapshot["records"]):
        add(
            digest("judge", model, fingerprint),
            "Judge",
            f"{model} agreement fell {drop:.1f} pp",
            "Compared with human decisions across two 30-day windows.",
            "",
            stamp,
            "medium",
            "Compare judges",
            "/calibration?view=monitor",
        )

    pilot = s.get(Autopilot, project)
    if pilot and pilot.history:
        event = pilot.history[0]
        alerted = set()
        for watch in event.get("watches", []):
            if watch.get("lastMatch"):
                if watch.get("matches"):
                    alerted.add(watch["ref"])
                add(
                    digest("watch", watch["pair"], watch["version"], str(watch["lastMatch"])),
                    "Autopilot",
                    watch["title"],
                    f"Matched again on watched version {watch['label']}",
                    watch["agent"],
                    datetime.fromtimestamp(watch["lastMatch"], UTC),
                    "high",
                    "Review watch",
                    "/audits/autopilot",
                )
        for p in event["patterns"]:
            if p["ref"] in alerted or (p.get("scenario") and not p["recurring"]):
                continue
            add(
                digest("pilot", p["ref"], *sorted(p["seen"])),
                "Autopilot",
                p["title"],
                f"{p['count']} matching traces · {p['fresh']} new",
                p["agent"],
                datetime.fromtimestamp(event["at"], UTC),
                "high" if p["recurring"] else "medium",
                "Review pattern",
                "/audits/autopilot",
            )
    return items


def report(s, project, now, items):
    members = {uid: name or email or "Member" for uid, name, email in active_members(s, project)}
    states = {
        row.item: row
        for row in s.scalars(
            select(InboxState).where(
                InboxState.project_id == project, InboxState.item.in_(list(items))
            )
        )
    }
    rows = []
    for key, item in items.items():
        state = states.get(key)
        until = utc(state.snoozed_until) if state and state.snoozed_until else None
        rows.append(
            dict(
                **item,
                revision=state.revision if state else "",
                owner=state.owner if state and state.owner in members else "",
                resolved=bool(state and state.resolved),
                snoozedUntil=until if until and until > now else None,
            )
        )
    ranks = {"high": 0, "medium": 1, "low": 2}
    rows.sort(key=lambda row: (ranks.get(row["priority"], 1), -row["at"].timestamp(), row["id"]))
    return dict(
        project=project,
        items=rows,
        agents=s.scalar(select(func.count()).select_from(Agent).where(Agent.project_id == project)),
        members=[dict(id=k, name=v) for k, v in members.items()],
    )


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern="^[a-f0-9]{64}$")
    revision: str = Field(max_length=36)
    project: str = Field(max_length=36)
    action: Literal["assign", "snooze", "resolve", "reopen"]
    value: str = Field(default="", max_length=36)


@router.get("")
def read(response: Response, caller: Principal = Depends(require_user)):
    response.headers["Cache-Control"] = "private, no-store"
    now = datetime.now(UTC)
    with SyncSessionLocal() as s:
        return report(s, caller.project_id, now, collect(s, caller.project_id, now))


@router.post("")
def edit(body: Edit, caller: Principal = Depends(require_user)):
    now = datetime.now(UTC)
    project = caller.project_id
    stale = HTTPException(409, "Inbox changed. Refresh before editing.")
    if body.project != project:
        raise stale
    with SyncSessionLocal() as s:
        items = collect(s, project, now)
        if body.id not in items:
            raise stale
        state = s.get(InboxState, (project, body.id), with_for_update=True)
        if body.revision != (state.revision if state else ""):
            raise stale
        if not state:
            state = InboxState(project_id=project, item=body.id, resolved=False)
        if body.action == "assign":
            if body.value and body.value not in {m.id for m in active_members(s, project)}:
                raise HTTPException(422, "Select a workspace member.")
            state.owner = body.value or None
        elif body.action == "snooze":
            if body.value not in ("0", "24") or state.resolved:
                raise HTTPException(422, "Select an available snooze period.")
            state.snoozed_until = now + timedelta(hours=24) if body.value == "24" else None
        else:
            state.resolved = body.action == "resolve"
            state.snoozed_until = None
        state.updated_at = now
        state.revision = str(uuid4())
        s.execute(
            delete(InboxState).where(
                InboxState.project_id == project,
                InboxState.updated_at < now - timedelta(days=90),
                InboxState.item.not_in(list(items)),
            )
        )
        s.add(state)
        try:
            s.commit()
        except IntegrityError as exc:
            raise stale from exc
        return report(s, project, now, items)
