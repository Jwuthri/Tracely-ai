"""Workspace replay inventory and opt-in nightly expiry, independent of trace billing."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import select

from tracely.infrastructure.blob import s3
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import Audit, AuditRollout, AuditRun, Project

log = structlog.get_logger()


def references(db, project):
    return db.execute(
        select(
            AuditRollout.id,
            AuditRollout.phase,
            AuditRollout.finished_at,
            AuditRollout.detail,
            AuditRun.audit_id,
            Audit.name,
            AuditRun.id,
        )
        .join(AuditRun, AuditRollout.run_id == AuditRun.id)
        .join(Audit, AuditRun.audit_id == Audit.id)
        .where(
            AuditRollout.project_id == project,
            AuditRun.project_id == project,
            Audit.project_id == project,
        )
    ).all()


def inventory(project: str) -> dict:
    with SyncSessionLocal() as db:
        days = db.get(Project, project).replay_retention_days
        rows = references(db, project)
    totals = {"recordings": 0, "frames": 0, "assets": 0}
    groups, owners, videos = {}, {}, defaultdict(set)
    for rid, _, _, detail, aid, name, run in rows:
        groups.setdefault(aid, {"id": aid, "name": name, "bytes": 0, "recordings": []})
        owners[rid] = aid
        for clip in (detail or {}).get("recordings", []):
            videos[clip["asset"]].add((aid, run, rid))

    recordings = []
    for obj in s3.replay_objects(project):
        kind, _, tail = obj["path"].partition("/")
        size = obj["Size"]
        totals[kind] += size
        if kind == "frames":
            aid = owners.get(tail.partition("/")[0])
            if aid:
                groups[aid]["bytes"] += size
        elif kind == "recordings":
            entry = {"asset": tail, "bytes": size, "created": obj["LastModified"].isoformat()}
            recordings.append(entry)
            counted = set()
            for aid, run, rid in sorted(videos[tail]):
                if aid not in counted:
                    groups[aid]["bytes"] += size
                    groups[aid]["recordings"].append({**entry, "run": run, "rollout": rid})
                    counted.add(aid)
    return {
        "retention_days": days,
        "bytes": sum(totals.values()),
        **totals,
        "videos": sorted(recordings, key=lambda x: x["bytes"], reverse=True),
        "audits": sorted((g for g in groups.values() if g["bytes"]), key=lambda g: -g["bytes"]),
    }


def protected(rows, cutoff):
    """Follow re-judge ancestry. A newer or unfinished reader protects shared media."""
    details = {row[0]: row[3] or {} for row in rows}
    keep = set()
    for rid, phase, finished, *_ in rows:
        if phase == "DONE" and finished and finished.replace(tzinfo=UTC) < cutoff:
            continue
        while rid and rid not in keep:
            keep.add(rid)
            rid = details.get(rid, {}).get("rejudge_of_rollout")
    return keep, {c["asset"] for r in keep for c in details.get(r, {}).get("recordings", [])}


def expire(project: str, days: int, now: datetime) -> int:
    if days not in (7, 30, 90):
        return 0
    cutoff = now - timedelta(days=days)
    with SyncSessionLocal() as db:
        if db.scalar(select(Project.replay_retention_days).where(Project.id == project)) != days:
            return 0
        keep, videos = protected(references(db, project), cutoff)
    deleted = 0
    for obj in s3.replay_objects(project):
        kind, _, tail = obj["path"].partition("/")
        if obj["LastModified"] >= cutoff:
            continue
        if kind == "frames" and tail.partition("/")[0] not in keep:
            deleted += s3.delete_replay_object(project, obj)
        elif kind == "recordings" and tail not in videos:
            deleted += s3.delete_replay_object(project, obj)
    return deleted


def sweep() -> dict:
    with SyncSessionLocal() as db:
        projects = db.execute(
            select(Project.id, Project.replay_retention_days).where(
                Project.replay_retention_days.is_not(None)
            )
        ).all()
    deleted = failed = 0
    now = datetime.now(UTC)
    for project, days in projects:
        try:
            deleted += expire(project, days, now)
        except Exception:
            log.exception("replay_expiry_failed", project_id=project)
            failed += 1
    return {"deleted": deleted, "failed": failed}
