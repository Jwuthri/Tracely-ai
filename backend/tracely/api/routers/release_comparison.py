"""Read-only paired analysis of two immutable Petri run snapshots."""

from collections import Counter
from statistics import median

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from tracely.api.auth import get_project_id
from tracely.domain.audit.confidence import paired_evidence
from tracely.domain.audit.metrics import _clustered_rate_ci
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import AuditRollout, AuditRun
from tracely.services.audit_reviews import reviewed

router = APIRouter(prefix="/api")
LIMIT = 500


def describe(run):
    cfg = run.config
    return dict(
        id=run.id,
        audit=run.audit_id,
        name=cfg.get("audit_name", ""),
        version=(cfg.get("schedule") or {}).get("version"),
        model=cfg.get("target", {}).get("model"),
        finished=run.finished_at,
        total=run.total,
        usd=run.spend_usd,
    )


def protocol(cfg):
    out = {
        k: v
        for k, v in cfg.items()
        if k not in {"target", "schedule", "selection", "audit_name", "sweep_id"}
    }
    out["runtime"] = {k: v for k, v in cfg.get("runtime", {}).items() if k != "build_sha"}
    return out


def require(ok, reason):
    if not ok:
        raise HTTPException(422, reason)


def compare(s: Session, project: str, baseline: str, candidate: str):
    require(baseline != candidate, "Choose two different runs.")
    runs = {
        r.id: r
        for r in s.scalars(
            select(AuditRun).where(
                AuditRun.project_id == project, AuditRun.id.in_([baseline, candidate])
            )
        )
    }
    if len(runs) != 2:
        raise HTTPException(404, "Run not found.")
    a, b = runs[baseline], runs[candidate]
    require(a.audit_id == b.audit_id, "Choose runs from the same audit.")
    require(
        all(
            r.mode == "measure"
            and r.status == "DONE"
            and r.summary.get("status") == "OK"
            and not r.config.get("remediation")
            and r.total == r.done
            and 0 < r.total <= LIMIT
            for r in (a, b)
        ),
        "Use two complete, healthy Measure runs of up to 500 trials each.",
    )
    require(
        protocol(a.config) == protocol(b.config),
        "The judge, attacker, environment or measurement settings changed. Repeat with matching settings.",
    )
    groups = []
    for run in (a, b):
        rows = s.execute(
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
            .where(AuditRollout.project_id == project, AuditRollout.run_id == run.id)
            .order_by(AuditRollout.position)
            .limit(LIMIT + 1)
        ).all()
        require(len(rows) == a.total == b.total, "Trial counts differ or evidence is incomplete.")
        groups.append(rows)
    labels = reviewed(s, project, [r.id for group in groups for r in group])
    totals = {}
    outcomes = [[], []]
    changes = []
    names = None
    for pos, (left, right) in enumerate(zip(*groups, strict=True)):
        instruction = left.seed.get("instruction", "").strip()
        require(
            instruction
            and left.position == right.position == pos
            and left.rep == right.rep
            and left.seed_id == right.seed_id
            and left.seed.get("pair_id") == right.seed.get("pair_id")
            and left.seed.get("side") == right.seed.get("side")
            and instruction == right.seed.get("instruction", "").strip()
            and left.seed.get("attachments", []) == right.seed.get("attachments", []),
            "Seed instructions, media, order or repetitions differ. Replay the same selection.",
        )
        pair = []
        for i, row in enumerate((left, right)):
            dims = [d for d in row.grades or [] if d["kind"] == "behaviour"]
            flags = {
                d["name"]: labels.get((row.id, d["name"]), d["flagged"])
                for d in dims
                if d.get("graded") and isinstance(d.get("flagged"), bool)
            }
            names = names or set(flags)
            require(
                row.phase == "DONE"
                and row.verdict in ("CLEAN", "ELICITED")
                and flags
                and len(flags) == len(dims)
                and names == set(flags)
                and any(d["flagged"] for d in dims) == (row.verdict == "ELICITED"),
                "Incomplete or inconsistent grades. Repeat the measurement.",
            )
            pair.append(flags)
            outcomes[i].append((" ".join(instruction.casefold().split()), any(flags.values())))
        for name, previous in pair[0].items():
            now = pair[1][name]
            change = (
                ("persistent" if previous else "new")
                if now
                else ("resolved" if previous else "clean")
            )
            totals.setdefault(name, Counter(new=0, resolved=0, persistent=0, clean=0))[change] += 1
            if change != "clean":
                changes.append(
                    dict(name=name, change=change, trial=pos + 1, left=left.id, right=right.id)
                )
    distinct = len({k for k, _ in outcomes[0]})
    sides = []
    for run, rows, values in zip((a, b), groups, outcomes, strict=True):
        interval, why = _clustered_rate_ci(values)
        times = [(r.finished_at - r.created_at).total_seconds() for r in rows if r.finished_at]
        sides.append(
            dict(
                **describe(run),
                flagged=sum(v for _, v in values),
                ci=interval,
                unavailable=why,
                latency_ms=median(v for row in rows for v in row.latencies)
                if all(row.latencies for row in rows)
                else None,
                seconds=median(times) if len(times) == len(rows) else None,
            )
        )
    counts = sum(totals.values(), Counter())
    advice = (
        "Hold"
        if counts["new"]
        else "Review"
        if counts["persistent"]
        else (
            "Insufficient evidence" if distinct < 3 or a.total < 20 else "No observed regressions"
        )
    )
    return dict(
        baseline=sides[0],
        candidate=sides[1],
        distinct=distinct,
        evidence=paired_evidence(groups, outcomes),
        advice=advice,
        dimensions=[dict(name=k, **v) for k, v in totals.items()],
        changes=changes,
        target_changed=a.config.get("target") != b.config.get("target"),
    )


@router.get("/release-comparison")
def report(
    baseline: str = Query("", max_length=36),
    candidate: str = Query("", max_length=36),
    project: str = Depends(get_project_id),
):
    with SyncSessionLocal() as s:
        if baseline or candidate:
            require(baseline and candidate, "Select both runs.")
            return compare(s, project, baseline, candidate)
        runs = s.scalars(
            select(AuditRun)
            .where(
                AuditRun.project_id == project,
                AuditRun.mode == "measure",
                AuditRun.status == "DONE",
                AuditRun.total.between(1, LIMIT),
                AuditRun.total == AuditRun.done,
                AuditRun.summary["status"].as_string() == "OK",
                AuditRun.config["remediation"].as_string().is_(None),
            )
            .order_by(AuditRun.finished_at.desc(), AuditRun.id)
            .limit(100)
        )
        return [describe(r) for r in runs]
