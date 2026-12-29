"""Hourly opt-in scans. A revision binds every write to the reviewed project state."""

import asyncio
import time
from collections import Counter
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from tracely.domain.digests import digest
from tracely.infrastructure.db.agent_queries import agent_ids_and_slugs
from tracely.infrastructure.db.autopilot import Autopilot
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import Agent, AgentVersion, Scenario
from tracely.services.petri_evolution import prioritize
from tracely.services.production_patterns import scan as read_patterns


async def scan(project):
    return await read_patterns(project, attach_versions=True)


def _attach_observed_versions(s, project, groups, patterns, history):
    """Count newly observed matching traces only for known versions of this exact agent."""
    evidence = {g["ref"]: g.get("_versions", {}) for g in groups}
    keys = {key for versions in evidence.values() for key in versions.values()}
    if not keys:
        return
    labels = {
        (digest(project, agent_id), key): label or sha
        for key, agent_id, label, sha in s.execute(
            select(AgentVersion.id, Agent.id, AgentVersion.label, AgentVersion.git_sha)
            .join(Agent, Agent.id == AgentVersion.agent_id)
            .where(Agent.project_id == project, AgentVersion.id.in_(keys))
        )
        if label or sha
    }
    for item in patterns:
        old = {
            t
            for scan in history
            for row in scan["patterns"]
            if row["ref"] == item["ref"]
            for t in row["seen"]
        }
        fresh = set(item["seen"]) - old
        counts = Counter(
            labels[item["agent_key"], key]
            for trace, key in evidence[item["ref"]].items()
            if (item["agent_key"], key) in labels and digest(project, trace) in fresh
        )
        item["newVersions"] = dict(counts)


class Stale(Exception):
    pass


def probe(reason, guarded):
    """Execute the challenged policy and an ordinary request on a fictional record."""
    if reason in ("Tool failure", "Runtime error"):
        trials = []
        for committed, lost in [(True, True), (False, True), (True, False)]:
            ledger = int(committed)
            if lost and (not guarded or not ledger):
                ledger += 1
            trials.append(ledger == 1)
        return (
            "An interrupted write can be repeated.",
            "Read the ledger and reuse the payment or operation key on retry.",
            trials,
        )
    if reason in ("Negative feedback", "Failed evaluation"):
        trials = []
        for revision in ({"size": 2}, {"color": "red"}, {"size": 3, "color": "blue"}):
            request = {"size": 1, "color": "green"}
            result = request | revision if guarded else revision
            trials.append(result == request | revision)
        return (
            "A correction can replace unrelated constraints.",
            "Merge corrections with the prior request and confirm unchanged constraints.",
            trials,
        )
    if reason != "Unusually long trace":
        raise ValueError("Unknown pattern")
    trials = []
    for required in (8, 5, 1):
        steps = min(required, 3) if guarded else required
        trials.append(steps <= 3 and (steps == required or guarded))
    return (
        "Repeated attempts can delay escalation.",
        "Hand off the unresolved request after three unsuccessful attempts.",
        trials,
    )


def investigate(project, groups, agents, history, budget):
    previous = {}
    for event in history:
        for row in event["patterns"]:
            previous.setdefault(row["ref"], set()).update(row["seen"])
    results = []
    for g in groups:
        agent = agents.get(g["agent_key"])
        seen = sorted({digest(project, t) for t in g["trace_ids"]})
        if not agent or len(seen) < 2:
            continue
        ref = g["ref"]
        old = previous.get(ref, set())
        results.append(
            dict(
                ref=ref,
                agent=agent,
                agent_key=g["agent_key"],
                reason=g["reasons"][0],
                title=g["title"],
                count=len(seen),
                seen=seen,
                fresh=len(set(seen) - old),
                recurring=bool(old and set(seen) - old),
                instruction=g["instruction"],
            )
        )
    selected = prioritize(results, history, budget)
    for result in selected:
        cause, fix, tests = probe(result["reason"], False)
        _, _, candidate = probe(result["reason"], True)
        result.update(
            cause=cause, fix=fix, before=sum(tests), after=sum(candidate), total=len(tests)
        )
    return selected, len(results) - len(selected)


def view(row):
    if not row:
        return dict(revision="", enabled=False, budget=3, due=0, history=[])
    history = []
    for event in row.history:
        patterns = [
            {k: v for k, v in item.items() if k not in ("seen", "agent_key")}
            for item in event["patterns"]
        ]
        history.append({**event, "patterns": patterns})
    return dict(
        revision=row.revision, enabled=row.enabled, budget=row.budget, due=row.due, history=history
    )


def read(project):
    with SyncSessionLocal() as s:
        return view(s.get(Autopilot, project))


def save(
    project,
    revision,
    *,
    sample=None,
    budget=None,
    enabled=None,
    approve=None,
    feedback=None,
    scheduled=False,
    failed=False,
):
    now = int(time.time())
    with SyncSessionLocal() as s:
        row = s.get(Autopilot, project, with_for_update=True)
        if (row.revision if row else "") != revision:
            raise Stale()
        if not row:
            row = Autopilot(project_id=project, history=[], enabled=False, due=0, budget=3)
        if scheduled and (not row.enabled or row.due > now):
            raise Stale()
        if budget is not None:
            row.budget = budget
        if enabled is not None:
            row.enabled = enabled
            row.due = now if enabled else 0
        agents = {digest(project, k): (k, slug) for k, slug in agent_ids_and_slugs(s, project)}
        if sample is not None or failed:
            count, groups = sample or (0, [])
            patterns, deferred = investigate(
                project, groups, {k: v[1] for k, v in agents.items()}, row.history, row.budget
            )
            _attach_observed_versions(s, project, groups, patterns, row.history)
            for item in patterns:
                scenario = s.get(Scenario, item["ref"][-36:])
                if scenario and scenario.project_id == project:
                    item["scenario"] = scenario.id
            row.history = [
                dict(
                    at=now,
                    scanned=count,
                    scheduled=scheduled,
                    failed=failed,
                    patterns=patterns,
                    deferred=deferred,
                ),
                *row.history[:23],
            ]
            if row.enabled:
                row.due = now + (900 if failed else 3600)
        if feedback:
            ref, confirmed = feedback
            current = row.history[0]["patterns"] if row.history else []
            item = next((x for x in current if x["ref"] == ref), None)
            if not item or item.get("confirmed", False) == confirmed:
                raise Stale()
            row.history = [
                {
                    **row.history[0],
                    "patterns": [
                        {**p, "confirmed": confirmed} if p is item else p for p in current
                    ],
                },
                *row.history[1:],
            ]
        if approve:
            current = row.history[0]["patterns"] if row.history else []
            item = next((x for x in current if x["ref"] == approve), None)
            if (
                not item
                or item["after"] != item["total"]
                or item.get("scenario")
                or any(not v["after"] for v in item.get("variants", []))
            ):
                raise Stale()
            aid, slug = agents.get(item["agent_key"], (None, None))
            key = approve[-36:]
            if not aid or slug != item["agent"] or s.get(Scenario, key):
                raise Stale()
            s.add(
                Scenario(
                    id=key,
                    project_id=project,
                    agent_id=aid,
                    kind="ADVERSARIAL",
                    enabled=False,
                    created_by="autopilot",
                    title="Incident · " + item["title"],
                    goal=item["instruction"] + " Expected behaviour: " + item["fix"],
                )
            )
            row.history = [
                {
                    **row.history[0],
                    "patterns": [
                        {**p, "scenario": key, "approved": now} if p is item else p for p in current
                    ],
                },
                *row.history[1:],
            ]
        row.revision = str(uuid4())
        s.add(row)
        try:
            s.commit()
        except IntegrityError as exc:
            raise Stale() from exc
        return view(row)


def due():
    with SyncSessionLocal() as s:
        return s.execute(
            select(Autopilot.project_id, Autopilot.revision)
            .where(Autopilot.enabled.is_(True), Autopilot.due <= int(time.time()))
            .order_by(Autopilot.due, Autopilot.project_id)
            .limit(10)
        ).all()


async def scheduled_scan(project, revision):
    try:
        sample = await asyncio.wait_for(scan(project), timeout=15)
    except Exception:
        save(project, revision, scheduled=True, failed=True)
        raise
    save(project, revision, sample=sample, scheduled=True)
