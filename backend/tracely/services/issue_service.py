"""Read models for the issue inbox, investigations and multi-case coverage."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from tracely.domain.failure.triage import divergence, metrics, steps
from tracely.infrastructure.db import issues as db
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.spans import TraceReader
from tracely.infrastructure.spans import issues as events
from tracely.infrastructure.text import message_text
from tracely.services.regression_service import CLUSTER_PROMOTE, NotFound, RegressionService


def inbox(
    s, project, days, agent, env, model, version, query, minimum, status, sort, asc, offset, limit
):
    end = datetime.now(timezone.utc)
    issues = dict(db.listing(s, project))
    names = {c.agent_id: name for c, name in issues.items()}
    by_id = {c.id: c for c in issues}
    grouped = defaultdict(list)
    search = set()
    query = query.strip().casefold()
    for tid, cid, match in db.inbox_members(s, project, query):
        if cid in by_id:
            grouped[tid].append(cid)
            if match:
                search.add(cid)
    start = end - timedelta(days=days)
    rows, pop = events.population(project, list(grouped), start, end, model, version)
    # A picked model or version must not remove its alternatives from the menus.
    traffic = events.population(project, list(grouped), start, end)[0] if model or version else rows
    active, environments, models, versions = {agent}, set(), set(), {version} - {""}
    for r in traffic:
        if not any(by_id[cid].agent_id == r["agent_id"] for cid in grouped[r["trace_id"]]):
            continue
        active.add(r["agent_id"])
        if agent in ("", r["agent_id"]):
            environments.add(r["env"])
            models.update(r["models"] or [])
            versions.update(r["versions"] or [])
    if agent:
        issues = {c: name for c, name in issues.items() if c.agent_id == agent}
    members = defaultdict(list)
    for r in rows:
        if env and r["env"] != env:
            continue
        r["ts"] = db.utc(r["ts"])
        for cid in grouped[r["trace_id"]]:
            if r["agent_id"] == by_id[cid].agent_id:
                members[cid].append(r)
    totals = Counter()
    counts = Counter()
    items = []
    owners = db.owners(s, project)
    for c, slug in issues.items():
        runs = members[c.id]
        if len(runs) < minimum:
            continue
        totals[c.agent_id] += len(runs)
        triage = c.triage or {}
        owner = owners.get(triage.get("owner"), "")
        if (
            query
            and c.id not in search
            and query
            not in " ".join([c.label, c.taxonomy, slug, c.signature, c.description, owner]).casefold()
        ):
            continue
        stats = metrics(
            runs,
            pop.get(c.agent_id, 0) if env in ("", "prod", "production") else 0,
            end,
            days,
            c.severity,
            triage.get("regressed"),
        )
        state = "open" if c.status in ("OPEN", "PROMOTED") else c.status.lower()
        tags = ["all", state]
        if state == "open":
            if triage.get("regressed"):
                tags.append("regressed")
            elif db.utc(c.first_seen_at) >= end - timedelta(days=1):
                tags.append("new")
            if stats["trending"]:
                tags.append("trending")
        counts.update(tags)
        if status in tags:
            items.append(
                dict(
                    id=c.id,
                    agent=slug,
                    agent_id=c.agent_id,
                    label=c.label,
                    taxonomy=c.taxonomy,
                    severity=c.severity,
                    owner=owner,
                    tags=tags,
                    last=max((r["ts"] for r in runs), default=db.utc(c.last_seen_at)),
                    **stats,
                )
            )
    for item in items:
        item["total"] = totals[item["agent_id"]]
        item["impact"] = item["count"] / max(1, item["total"])
    key = {"severity": "severity_rank", "frequency": "count", "growth": "today"}.get(sort, sort)

    def rank(row):
        val = row["today"] - row["prior"] if sort == "growth" else row[key]
        return (val if val is not None else -1, row["count"], row["last"])

    items.sort(key=rank, reverse=not asc)
    return dict(
        items=items[offset : offset + limit],
        counts=counts,
        total=len(items),
        agents={k: v for k, v in names.items() if k in active},
        models=sorted(models),
        envs=sorted(environments),
        versions=db.versions(s, names, versions),
    )


def investigation(s, project, c, ids, focus):
    triage = c.triage or {}
    reader = TraceReader()
    candidates = [
        dict(id=x.id, label=x.label)
        for x, _ in db.listing(s, project)
        if x.agent_id == c.agent_id and x.id != c.id
    ]
    cases = db.cases(s, project, db.case_ids(c))
    data = dict(
        triage=triage,
        owners=db.owners(s, project),
        targets=candidates,
        cases=cases,
        coverage={tid: case for tid, case in db.links(c).items() if any(x["id"] == case for x in cases)},
        recurrence=None,
        comparison=None,
    )
    for case in cases:
        if case["trace"] in ids:
            data["coverage"][case["trace"]] = case["id"]
    if triage.get("resolved"):
        since = datetime.fromisoformat(triage["resolved"])
        runs, _ = events.population(project, ids, since, datetime.now(timezone.utc))
        data["recurrence"] = sum(r["env"] in ("prod", "production") for r in runs)
    if not focus:
        return data
    spans = reader.read_spans(project, focus)
    if not spans:
        return data
    env = next((r["env"] for r in spans if r.get("env")), "prod")
    fail = steps(spans)
    passed = events.passing(project, c.agent_id, env, repo.advisory_score_names(s, project))
    own = set(ids)
    peers = [r["trace_id"] for r in passed if r["trace_id"] not in own]
    meta = reader.member_meta(project, [focus, *peers])

    def words(t):
        return set(message_text(meta.get(t, {}).get("input", "")).lower().split())

    source = words(focus)
    peer = max(
        peers, key=lambda t: len(words(t) & source) / max(1, len(words(t) | source)), default=None
    )
    good = steps(reader.read_spans(project, peer)) if peer else []
    data["comparison"] = dict(
        failure=focus,
        success=peer,
        failing=fail,
        passing=good,
        difference=divergence(fail, good) if good else None,
        env=env,
    )
    return data


def cover(s, project, cid, tids):
    c = repo.cluster_get(s, project, cid)
    if not c or c.status == "MERGED":
        raise LookupError("Issue not found")
    if not tids or set(tids) - {m.trace_id for m in repo.cluster_members(s, c.id)}:
        raise ValueError("Select traces from this issue.")
    svc = RegressionService(s)
    for tid in dict.fromkeys(tids):
        try:
            case = svc.promote_trace(
                project, tid, title=f"{c.label} · {tid[:12]}", created_by=CLUSTER_PROMOTE
            )
        except NotFound as exc:
            raise ValueError("A trace expired. Refresh and choose another example.") from exc
        # Each capture commits independently. Keep partial progress on retry.
        c = db.lock(s, project, [cid]).get(cid)
        if not c or c.status == "MERGED" or not db.has_member(s, cid, tid):
            raise ValueError("Membership changed during capture. Refresh the issue.")
        if db.links(c).get(tid) != case.id:
            db.update(c, "Linked regression case", cases={**db.links(c), tid: case.id})
        s.commit()
    return cid
