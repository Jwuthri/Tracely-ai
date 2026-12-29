"""Monitor human-reviewed Petri judge votes without exposing blind review data."""

import hashlib
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from math import isfinite

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from tracely.api.auth import require_user
from tracely.auth import Principal
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.judge_monitor import JudgeReference
from tracely.infrastructure.db.models import AuditReview, AuditRollout, AuditRun, ConsensusVote
from tracely.infrastructure.llm.provider import resolve_rate
from tracely.services.audit_reviews import dimensions, eligible, votes

router = APIRouter(prefix="/api/judge-monitor")
LIMIT = 1000


class Freeze(BaseModel):
    model_config = ConfigDict(extra="forbid")
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


def utc(value):
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def price(model):
    rates = resolve_rate(model)
    if rates and all(n is not None and isfinite(n) and n >= 0 for n in rates):
        return (rates[0] * 10000 + rates[1] * 1000) / 1_000_000
    return None


def live(s, project, now):
    # Whole UTC days keep period boundaries stable while a user reviews a snapshot.
    end = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    opinions = (
        select(AuditReview.rollout_id)
        .where(AuditReview.project_id == project)
        .union(select(ConsensusVote.rollout_id).where(ConsensusVote.project_id == project))
    )
    trials = s.execute(
        select(AuditRollout.id, AuditRollout.finished_at, AuditRollout.scores, AuditRun.audit_id)
        .join(AuditRun, AuditRun.id == AuditRollout.run_id)
        .where(
            *eligible(project),
            AuditRollout.id.in_(opinions),
            AuditRollout.finished_at >= end - timedelta(days=120),
            AuditRollout.finished_at <= now,
        )
        .order_by(AuditRollout.finished_at.desc(), AuditRollout.id)
        .limit(LIMIT + 1)
    ).all()
    ids = [t.id for t in trials[:LIMIT]]
    groups = defaultdict(dict)
    # Independent votes override the same person's shared correction.
    for table in (AuditReview, ConsensusVote):
        for r in s.scalars(
            select(table).where(
                table.project_id == project, table.rollout_id.in_(ids), table.created_at <= now
            )
        ):
            groups[r.rollout_id, r.dimension][r.reviewer] = r
    records = []
    for t in trials[:LIMIT]:
        at = utc(t.finished_at)
        for grade in dimensions(t.scores):
            name = grade["name"]
            people = list(groups[t.id, name].values())
            yes = sum(p.flagged for p in people)
            if len(people) < 2 or yes * 2 == len(people):
                continue
            panel = votes(grade)
            if any(p.votes != panel for p in people):
                continue
            records.append(
                dict(
                    trial=t.id,
                    audit=t.audit_id,
                    dimension=name,
                    truth=yes * 2 > len(people),
                    day=at.date().isoformat(),
                    period=(now.date() - at.date()).days // 30,
                    panel=panel,
                )
            )
    prices = {m: price(m) for m in sorted({k for r in records for k in r["panel"]})}
    data = dict(records=records, prices=prices, truncated=len(trials) > LIMIT)
    digest = hashlib.sha256(json.dumps([project, data], sort_keys=True).encode()).hexdigest()
    return data, digest


def view(snapshot):
    # Return joint counts for matched comparisons, never reviewers, prompts or individual IDs.
    counts = Counter(
        (r["audit"], r["dimension"], r["period"], r["truth"], tuple(sorted(r["panel"].items())))
        for r in snapshot["records"]
    )
    return dict(
        prices=snapshot["prices"],
        truncated=snapshot["truncated"],
        groups=[
            dict(audit=a, dimension=d, period=p, truth=y, panel=dict(panel), n=n)
            for (a, d, p, y, panel), n in counts.items()
        ],
    )


@router.get("")
def monitor(
    response: Response,
    version: int | None = Query(None, ge=1),
    caller: Principal = Depends(require_user),
):
    response.headers["Cache-Control"] = "private, no-store"
    project = caller.project_id
    now = datetime.now(UTC)
    with SyncSessionLocal() as s:
        if version:
            item = s.get(JudgeReference, (project, version))
            if not item:
                raise HTTPException(404, "Reference set unavailable.")
            snapshot, digest, now = item.snapshot, item.digest, utc(item.created_at)
        else:
            snapshot, digest = live(s, project, now)
        history = s.execute(
            select(JudgeReference.version, JudgeReference.created_at, JudgeReference.digest)
            .where(JudgeReference.project_id == project)
            .order_by(JudgeReference.version.desc())
        )
        return dict(
            **view(snapshot),
            digest=digest,
            asOf=now,
            versions=[dict(version=v, saved=utc(at), digest=d) for v, at, d in history],
        )


@router.post("")
def freeze(body: Freeze, caller: Principal = Depends(require_user)):
    project = caller.project_id
    now = datetime.now(UTC)
    with SyncSessionLocal() as s:
        data, digest = live(s, project, now)
        if not data["records"] or digest != body.digest:
            raise HTTPException(
                409, "The sample changed or has no consensus. Refresh before saving."
            )
        version = s.scalar(
            select(JudgeReference.version)
            .where(JudgeReference.project_id == project)
            .order_by(JudgeReference.version.desc())
            .limit(1)
        )
        item = JudgeReference(
            project_id=project,
            version=(version or 0) + 1,
            created_at=now,
            snapshot=data,
            digest=digest,
        )
        s.add(item)
        try:
            s.commit()
        except IntegrityError as exc:
            raise HTTPException(
                409, "Reference already saved or changed. Refresh the monitor."
            ) from exc
        return {"version": item.version}
