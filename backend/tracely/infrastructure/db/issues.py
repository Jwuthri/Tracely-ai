"""Issue identity and curation. Callers own the transaction."""

from collections import Counter
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracely.domain.failure.signature import medoid
from tracely.infrastructure.db.models import (
    Agent,
    AgentVersion,
    ClusterMember,
    EvaluationCase,
    FailureCluster,
    GateCase,
    GateRun,
    OrgMembership,
    Project,
    User,
)


def utc(t):
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def owners(s, project):
    users = s.scalars(
        select(User)
        .join(OrgMembership, User.id == OrgMembership.user_id)
        .join(Project, Project.organization_id == OrgMembership.organization_id)
        .where(Project.id == project, User.is_active.is_(True))
        .order_by(User.display_name, User.email)
    )
    return {u.id: u.display_name or u.email or u.id[:8] for u in users}


def listing(s, project):
    return s.execute(
        select(FailureCluster, Agent.slug)
        .join(Agent)
        .where(
            FailureCluster.project_id == project,
            Agent.project_id == project,
            FailureCluster.status != "MERGED",
        )
        .order_by(FailureCluster.id)
    ).all()


def inbox_members(s, project, query):
    """Stream identifiers only unless matching the search against member evidence."""
    cols = [ClusterMember.trace_id, ClusterMember.cluster_id]
    if query:
        cols.extend([ClusterMember.summary, ClusterMember.evidence])
    q = select(*cols).join(FailureCluster).where(FailureCluster.project_id == project)
    for row in s.execute(q.execution_options(yield_per=1000)):
        match = bool(
            query and query in (row.summary + " " + (row.evidence or {}).get("signature", "")).casefold()
        )
        yield row.trace_id, row.cluster_id, match


def memberships(s, project, agent=None):
    q = select(ClusterMember).join(FailureCluster).where(FailureCluster.project_id == project)
    if agent:
        q = q.where(FailureCluster.agent_id == agent)
    return s.scalars(q)


def lookup(s, project, tid, agent):
    return s.scalar(
        select(FailureCluster)
        .join(ClusterMember)
        .where(
            FailureCluster.project_id == project,
            FailureCluster.agent_id == agent,
            ClusterMember.trace_id == tid,
        )
        .order_by(FailureCluster.id)
        .limit(1)
    )


def elect(s, cid):
    rows = list(s.scalars(select(ClusterMember).where(ClusterMember.cluster_id == cid)))
    if rows:
        chosen = medoid({r.trace_id: (r.evidence or {}).get("signature") or r.summary for r in rows})
        for m in rows:
            if m.is_medoid != (m.trace_id == chosen):
                m.is_medoid = m.trace_id == chosen
    return rows


def lock(s, project, ids):
    return {
        c.id: c
        for c in s.scalars(
            select(FailureCluster)
            .where(FailureCluster.project_id == project, FailureCluster.id.in_(ids))
            .order_by(FailureCluster.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    }


def cases(s, project, ids):
    if not ids:
        return []
    result = {
        c.id: dict(
            id=c.id, title=c.title, trace=c.source_trace_id, status=c.status, gate=None, verdict=None
        )
        for c in s.scalars(
            select(EvaluationCase).where(
                EvaluationCase.project_id == project, EvaluationCase.id.in_(ids)
            )
        )
    }
    for cid, verdict, gate in s.execute(
        select(GateCase.evaluation_case_id, GateCase.verdict, GateRun.id)
        .join(GateRun)
        .where(GateRun.project_id == project, GateCase.evaluation_case_id.in_(result))
        .order_by(GateRun.created_at.desc(), GateRun.id)
    ):
        if not result[cid]["gate"]:
            result[cid].update(gate=gate, verdict=verdict)
    return list(result.values())


def links(cl):
    return dict((cl.triage or {}).get("cases", {}))


def case_ids(cl):
    return set(links(cl).values()) | ({cl.candidate_case_id} if cl.candidate_case_id else set())


def update(cl, action, **values):
    event = dict(action=action, at=datetime.now(timezone.utc).isoformat())
    old = cl.triage or {}
    cl.triage = {**old, **values, "history": [*old.get("history", [])[-49:], event]}


def recurred(cl, when, env):
    """Reopen a resolved issue when a production failure from after the resolution joins it."""
    resolved = (cl.triage or {}).get("resolved")
    if (
        cl.status == "RESOLVED"
        and resolved
        and when > datetime.fromisoformat(resolved)
        and env in ("prod", "production")
    ):
        cl.status = "OPEN"
        update(cl, "Recurred in production", regressed=when.isoformat())


def edit(s: Session, project, cid, action, value="", tids=(), *, automatic=False):
    pair = action in ("merge", "move")
    locked = lock(s, project, [cid, value] if pair else [cid])
    src = locked.get(cid)
    if not src or src.status == "MERGED":
        raise LookupError("Issue no longer available")
    now = datetime.now(timezone.utc).isoformat()
    if action == "rename" and value:
        src.label = value
        update(src, "Renamed", renamed=True)
    elif action == "assign" and (not value or value in owners(s, project)):
        update(src, "Assigned" if value else "Unassigned", owner=value)
    elif action in ("resolve", "reopen", "ignore"):
        src.status = {"resolve": "RESOLVED", "reopen": "OPEN", "ignore": "IGNORED"}[action]
        update(
            src,
            {"resolve": "Resolved", "reopen": "Reopened", "ignore": "Ignored"}[action],
            regressed=None,
            **({"resolved": now} if action == "resolve" else {}),
        )
    elif action == "confirm" and value:
        update(src, "Confirmed cause", confirmed=value)
    elif action == "clear":
        update(src, "Cleared confirmation", confirmed=None)
    elif pair or action == "split":
        rows = elect(s, cid)
        selected = rows if action == "merge" else [m for m in rows if m.trace_id in tids]
        if not selected or (
            action != "merge" and (len(selected) != len(set(tids)) or len(selected) == len(rows))
        ):
            raise ValueError("Choose some of the issue’s traces. Use Merge for the entire issue.")
        if pair:
            dst = locked.get(value)
            if not dst or dst == src or dst.agent_id != src.agent_id or dst.status == "MERGED":
                raise ValueError("Choose another issue for the same agent.")
        elif value:
            dst = FailureCluster(
                id=str(uuid4()),
                project_id=project,
                agent_id=src.agent_id,
                cluster_key=str(uuid4()),
                signature=(selected[0].evidence or {}).get("signature", src.signature),
                taxonomy=src.taxonomy,
                label=value,
                triage={"renamed": not automatic},
            )
            s.add(dst)
            s.flush()
        else:
            raise ValueError("Give the new issue a name.")
        # Only a person draws a manual boundary, and analysis never lifts one.
        curated = {} if automatic else {"curated": True}
        source_first, source_last = utc(src.first_seen_at), utc(src.last_seen_at)
        dest_first, dest_last = utc(dst.first_seen_at), utc(dst.last_seen_at)
        old_links = links(src)
        new_links = links(dst)
        for m in selected:
            if s.get(ClusterMember, (dst.id, m.trace_id)):
                s.delete(m)
            else:
                m.cluster_id = dst.id
                m.evidence = {**(m.evidence or {}), "match": "semantic" if automatic else "manual"}
            if m.trace_id in old_links:
                new_links[m.trace_id] = old_links.pop(m.trace_id)
        if src.candidate_case_id:
            legacy = s.get(EvaluationCase, src.candidate_case_id)
            if (
                legacy
                and legacy.project_id == project
                and (action == "merge" or legacy.source_trace_id in {r.trace_id for r in selected})
            ):
                new_links.setdefault(legacy.source_trace_id, legacy.id)
                src.candidate_case_id = None
        if action == "merge":
            from tracely.infrastructure.db import fixes

            fixes.move(s, project, src.id, dst.id)
            src.status = "MERGED"
            update(src, "Merged", redirect=dst.id, cases={}, automatic=automatic)
            new_links.update(old_links)
        else:
            update(
                src,
                "Reclassified" if automatic else "Moved traces",
                cases=old_links,
                **curated,
            )
        update(
            dst,
            "Grouped by analysis"
            if automatic
            else ("Merged issue" if action == "merge" else "Added traces"),
            cases=new_links,
            **curated,
        )
        s.flush()
        for issue in (src, dst):
            current = elect(s, issue.id)
            issue.count = len(current)
            if current:
                issue.first_seen_at = min(utc(m.added_at) for m in current)
                issue.last_seen_at = max(utc(m.added_at) for m in current)
        if action == "merge":
            dst.first_seen_at = min(source_first, dest_first)
            dst.last_seen_at = max(source_last, dest_last)
        return dst.id
    else:
        raise ValueError("Invalid issue change")
    return cid


def versions(s, agents, ids):
    if not ids:
        return {}
    rows = s.scalars(
        select(AgentVersion).where(AgentVersion.agent_id.in_(agents), AgentVersion.id.in_(ids))
    ).all()
    names = {v.id: v.label or v.config_hash for v in rows}
    seen = Counter(names.values())
    # Every agent can have its own "v1". Add the agent when the name alone is ambiguous.
    return {
        v.id: f"{names[v.id]} · {agents[v.agent_id]}" if seen[names[v.id]] > 1 else names[v.id]
        for v in rows
    }


def has_member(s, cid, tid):
    return s.get(ClusterMember, (cid, tid)) is not None
