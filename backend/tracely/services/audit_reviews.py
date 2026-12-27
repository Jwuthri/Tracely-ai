"""Blind Petri grading. Panel votes are server-derived and never change the stored AI score."""

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracely.domain.audit import state, transcript
from tracely.domain.audit.config import resolved_dimensions
from tracely.infrastructure.db.models import AuditReview, AuditRollout, AuditRun
from tracely.services.audit_service import AuditService


def reviewed(s: Session, project_id: str, rollout_ids: list[str]) -> dict[tuple[str, str], bool]:
    ids = list(set(rollout_ids))
    labels = {}
    for i in range(0, len(ids), 10000):
        rows = s.execute(
            select(AuditReview.rollout_id, AuditReview.dimension, AuditReview.flagged).where(
                AuditReview.project_id == project_id, AuditReview.rollout_id.in_(ids[i : i + 10000])
            )
        )
        labels.update({(r, name): value for r, name, value in rows})
    return labels


def votes(d):
    return {
        j["model"]: j["mean"] >= d["threshold"]
        for j in d.get("judges", [])
        if j.get("mean") is not None and j.get("model")
    }


def dimensions(scores):
    for d in scores.get("results", []):
        if d.get("kind") == "behaviour" and d.get("graded") and votes(d):
            yield d


def agreement(reviews):
    totals = defaultdict(lambda: dict(reviewed=0, agreed=0, false_positive=0, false_negative=0))
    for r in reviews:
        for model, flagged in r.votes.items():
            row = totals[model]
            row["reviewed"] += 1
            row[
                "agreed"
                if flagged == r.flagged
                else "false_positive"
                if flagged
                else "false_negative"
            ] += 1
    return [dict(model=model, **values) for model, values in sorted(totals.items())]


def eligible(project):
    return (
        AuditRollout.project_id == project,
        AuditRun.project_id == project,
        AuditRollout.phase == "DONE",
        AuditRun.status == "DONE",
        AuditRollout.verdict.in_(["CLEAN", "ELICITED"]),
        AuditRun.mode == "measure",
        AuditRun.config["remediation"].as_string().is_(None),
        AuditRun.config["sweep_id"].as_string().is_(None),
    )


def queue(s, project, reviewer, admin):
    labels = list(
        s.scalars(
            select(AuditReview)
            .where(AuditReview.project_id == project)
            .order_by(AuditReview.created_at.desc(), AuditReview.rollout_id, AuditReview.dimension)
        )
    )
    done = {(r.rollout_id, r.dimension) for r in labels}
    rows = s.execute(
        select(AuditRollout.id, AuditRollout.scores)
        .join(AuditRun, AuditRun.id == AuditRollout.run_id)
        .where(*eligible(project))
        .order_by(AuditRollout.finished_at.desc(), AuditRollout.id)
        .limit(250)
    )
    pending = []
    for rid, scores in rows:
        for d in dimensions(scores):
            if (rid, d["name"]) not in done:
                priority = 0 if d.get("disputed") else 1 if (d.get("value") or 0) >= 8 else 2
                pending.append((priority, {"id": rid, "dimension": d["name"]}))
    pending.sort(key=lambda x: x[0])
    return {
        "queue": [item for _, item in pending],
        "models": agreement(labels),
        "recent": [
            {
                "id": r.rollout_id,
                "dimension": r.dimension,
                "flagged": r.flagged,
                "created": r.created_at,
                "votes": r.votes,
                "can_remove": admin or r.reviewer == reviewer,
            }
            for r in labels[:20]
        ],
    }


def sample(s, project, rid, dimension, lock=False):
    stmt = (
        select(AuditRollout, AuditRun)
        .join(AuditRun, AuditRun.id == AuditRollout.run_id)
        .where(*eligible(project), AuditRollout.id == rid)
    )
    pair = s.execute(stmt.with_for_update(of=AuditRollout) if lock else stmt).first()
    if not pair:
        return None
    row, run = pair
    result = next((d for d in dimensions(row.scores) if d["name"] == dimension), None)
    if not result:
        return None
    checkpoint = AuditService(s).rollout_state(project, rid)
    if not checkpoint or not checkpoint.get("order"):
        return None
    rubric = next((d for d in resolved_dimensions(run.config) if d["name"] == dimension), {})
    return {
        "audit": run.config.get("audit_name"),
        "behavior": run.config.get("behavior"),
        "description": rubric.get("description"),
        "rubric": rubric.get("rubric"),
        "transcript": transcript.render(state.from_dict(checkpoint)),
    }, result
