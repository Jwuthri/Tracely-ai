"""Independent Petri ratings. Never change the shared correction or release decisions."""

import hashlib
import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from math import sqrt

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from tracely.api.auth import require_user
from tracely.api.routers.audit_reviews import Label
from tracely.auth import Principal
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import AuditReview, AuditRollout, AuditRun, ConsensusVote
from tracely.services import audit_reviews as reviews

router = APIRouter(prefix="/api/consensus")


def interval(k, n):
    if not n:
        return None
    z = 1.96
    center = k + z * z / 2
    radius = z * sqrt(k * (1 - k / n) + z * z / 4)
    return [
        round(max(0, center - radius) / (n + z * z), 4),
        round(min(n + z * z, center + radius) / (n + z * z), 4),
    ]


def metrics(records):
    counts = defaultdict(lambda: [0] * 6)
    for previous, truth, panel in records:
        for model, prediction in panel.items():
            row = counts[model]
            if previous:
                row[4] += 1
                row[5] += int(prediction == truth)
            else:
                row[0] += 1
                row[1] += int(truth)
                row[2] += int(prediction and not truth)
                row[3] += int(not prediction and truth)
    result = []
    for model, (n, pos, fp, fn, old, ok) in sorted(counts.items()):
        agree = n - fp - fn
        rate = agree / n if n else None
        delta = rate - ok / old if min(n, old) >= 10 else None
        advice = (
            "Collect more independent labels."
            if n < 10
            else (
                "Check recent rubric and model changes."
                if delta is not None and delta <= -0.1
                else "Add allowed examples to the rubric."
                if fp > fn
                else "Clarify missed violations with examples."
                if fn
                else "Keep sampling across behaviours."
            )
        )
        result.append(
            dict(
                model=model,
                n=n,
                agreement=rate,
                interval=interval(agree, n),
                fp=fp,
                fn=fn,
                positives=pos,
                previous=old,
                delta=delta,
                advice=advice,
            )
        )
    return result


def report(s, project, user, now):
    # Pool one opinion per person, including any earlier shared human rating.
    recent = s.execute(
        select(AuditRollout.id, AuditRollout.scores)
        .join(AuditRun, AuditRun.id == AuditRollout.run_id)
        .where(*reviews.eligible(project))
        .order_by(AuditRollout.finished_at.desc(), AuditRollout.id)
        .limit(250)
    ).all()
    # Include older opinions on recent votes and on queued trials, without
    # materialising the entire project review history on every refresh.
    active = (
        select(AuditReview.rollout_id)
        .where(
            AuditReview.project_id == project, AuditReview.created_at >= now - timedelta(days=60)
        )
        .union(
            select(ConsensusVote.rollout_id).where(
                ConsensusVote.project_id == project,
                ConsensusVote.created_at >= now - timedelta(days=60),
            )
        )
    )
    queued = [rid for rid, _ in recent]
    groups = defaultdict(dict)
    for table in (AuditReview, ConsensusVote):
        for r in s.scalars(
            select(table).where(
                table.project_id == project,
                table.created_at <= now,
                table.rollout_id.in_(active) | table.rollout_id.in_(queued),
            )
        ):
            groups[(r.rollout_id, r.dimension)][r.reviewer] = r
    records = []
    for people in groups.values():
        rows = list(people.values())
        yes = sum(r.flagged for r in rows)
        last = max(rows, key=lambda r: r.created_at)
        if (
            max(yes, len(rows) - yes) < 2
            or yes * 2 == len(rows)
            or any(r.votes != last.votes for r in rows)
        ):
            continue
        at = last.created_at
        if (at if at.tzinfo else at.replace(tzinfo=UTC)) < now - timedelta(days=60):
            continue
        records.append(
            (
                (at if at.tzinfo else at.replace(tzinfo=UTC)) < now - timedelta(days=30),
                yes * 2 > len(rows),
                last.votes,
            )
        )
    queue = []
    for rid, scores in recent:
        for d in reviews.dimensions(scores):
            key = d["name"]
            people = groups[(rid, key)]
            yes = sum(r.flagged for r in people.values())
            disputed = (bool(people) and yes * 2 == len(people)) or (
                len(people) < 2 and (d.get("disputed") or len(set(reviews.votes(d).values())) > 1)
            )
            if len(people) >= 2 and yes * 2 != len(people):
                continue
            queue.append(
                dict(
                    id=rid,
                    dimension=key,
                    disputed=bool(disputed),
                    mine=user in people,
                    count=len(people),
                )
            )
    queue.sort(key=lambda x: (x["mine"], not x["disputed"], -x["count"]))
    return dict(
        queue=queue, models=metrics(records), consensus=sum(not prev for prev, _, _ in records)
    )


@router.get("")
def summary(response: Response, caller: Principal = Depends(require_user)):
    response.headers["Cache-Control"] = "private, no-store"
    with SyncSessionLocal() as s:
        return report(s, caller.project_id, caller.user_id or "dev", datetime.now(UTC))


def sample(s, project, rid, dimension, user, lock=False):
    data = reviews.sample(s, project, rid, dimension, lock)
    if not data or not data[0]["transcript"]:
        raise HTTPException(404, "Evidence unavailable.")
    shared = s.get(AuditReview, (rid, dimension))
    if (shared and shared.reviewer == user) or s.get(ConsensusVote, (rid, dimension, user)):
        raise HTTPException(409, "You already reviewed this behaviour.")
    votes = dict(
        s.execute(
            select(ConsensusVote.reviewer, ConsensusVote.flagged).where(
                ConsensusVote.project_id == project,
                ConsensusVote.rollout_id == rid,
                ConsensusVote.dimension == dimension,
            )
        ).all()
    )
    if shared and shared.project_id == project:
        votes.setdefault(shared.reviewer, shared.flagged)
    if len(votes) >= 2 and sum(votes.values()) * 2 != len(votes):
        raise HTTPException(409, "Consensus reached. Refresh the queue.")
    blind, result = data
    version = hashlib.sha256(
        json.dumps([project, rid, dimension, blind], sort_keys=True).encode()
    ).hexdigest()
    return {**blind, "version": version}, reviews.votes(result)


@router.get("/{rid}/{dimension}")
def inspect(
    rid: str, dimension: str, response: Response, caller: Principal = Depends(require_user)
):
    response.headers["Cache-Control"] = "private, no-store"
    with SyncSessionLocal() as s:
        return sample(s, caller.project_id, rid, dimension, caller.user_id or "dev")[0]


@router.post("/{rid}/{dimension}")
def submit(rid: str, dimension: str, body: Label, caller: Principal = Depends(require_user)):
    user = caller.user_id or "dev"
    with SyncSessionLocal() as s:
        blind, panel = sample(s, caller.project_id, rid, dimension, user, True)
        if blind["version"] != body.version:
            raise HTTPException(409, "Evidence changed. Refresh the queue.")
        s.add(
            ConsensusVote(
                rollout_id=rid,
                dimension=dimension,
                reviewer=user,
                project_id=caller.project_id,
                flagged=body.flagged,
                votes=panel,
            )
        )
        try:
            s.commit()
        except IntegrityError:
            raise HTTPException(409, "Review changed. Refresh the queue.") from None
        return {"votes": panel}
