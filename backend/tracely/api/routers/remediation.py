"""Paired prompt experiments. Both arms are isolated from the saved audit and its headline."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from tracely.api.auth import require_user
from tracely.api.routers import audits
from tracely.auth import Principal
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.models import AuditRollout, AuditRun
from tracely.services.audit_service import AuditError, AuditService

router = APIRouter(prefix="/api")


class Experiment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    addition: str = Field(min_length=1, max_length=4000)
    budget_usd: float = Field(strict=True, gt=0, allow_inf_nan=False)


def _source(s, project, rid, *, lock=False):
    q = select(AuditRollout).where(AuditRollout.project_id == project, AuditRollout.id == rid)
    row = s.scalar(q.with_for_update() if lock else q)
    if not row:
        raise HTTPException(404, "Rollout not found.")
    source = repo.audit_run_get(s, project, row.run_id)
    if (
        not source
        or row.phase != "DONE"
        or row.verdict != "ELICITED"
        or source.config.get("remediation")
    ):
        raise HTTPException(409, "Choose an elicited rollout from the original audit.")
    return row, source


def _pair(s, project, audit_id, rid):
    runs = s.scalars(
        select(AuditRun)
        .where(
            AuditRun.project_id == project,
            AuditRun.audit_id == audit_id,
            AuditRun.config["remediation"]["source"].as_string() == rid,
        )
        .order_by(AuditRun.created_at.desc(), AuditRun.id.desc())
    )
    pair = {}
    for run in runs:
        info = run.config["remediation"]
        if pair and info["pair"] != next(iter(pair.values())).config["remediation"]["pair"]:
            continue
        pair[info["arm"]] = run
        if len(pair) == 2:
            break
    return pair


def _report(s, source, pair):
    result = {"audit_id": source.audit_id, "arms": {}, "outcome": "not_run"}
    if not pair:
        return result
    result["addition"] = next(iter(pair.values())).config["remediation"]["addition"]
    for arm, run in pair.items():
        rows = repo.audit_rollouts_list(s, run.id)
        row = rows[0] if len(rows) == 1 else None
        decisive = row and run.status == "DONE" and row.phase == "DONE"
        result["arms"][arm] = {
            "id": run.id,
            "status": run.status,
            "spend_usd": run.spend_usd,
            "verdict": row.verdict if decisive else "",
            "disputed": bool(
                row and any(d.get("disputed") for d in (row.scores or {}).get("results", []))
            ),
        }
    arms = result["arms"]
    if any(a["status"] == "RUNNING" for a in arms.values()):
        result["outcome"] = "running"
    elif arms.get("baseline", {}).get("verdict") != "ELICITED" or any(
        a["disputed"] for a in arms.values()
    ):
        result["outcome"] = "inconclusive"
    else:
        result["outcome"] = {"ELICITED": "reproduced", "CLEAN": "not_reproduced"}.get(
            arms.get("candidate", {}).get("verdict"), "inconclusive"
        )
    return result


@router.get("/audit-rollouts/{rid}/remediation")
def read_experiment(rid: str, caller: Principal = Depends(require_user)):
    with audits.SyncSessionLocal() as s:
        _, source = _source(s, caller.project_id, rid)
        return _report(s, source, _pair(s, caller.project_id, source.audit_id, rid))


@router.post("/audit-rollouts/{rid}/remediation")
def experiment(rid: str, body: Experiment, caller: Principal = Depends(require_user)):
    from uuid import uuid4

    project = caller.project_id
    addition = body.addition.strip()
    if not addition or "\x00" in addition:
        raise HTTPException(422, "Enter the prompt change to test.")
    with audits.SyncSessionLocal() as s:
        row, source = _source(s, project, rid, lock=True)
        if any(r.status == "RUNNING" for r in _pair(s, project, source.audit_id, rid).values()):
            raise HTTPException(409, "This comparison is still running.")
        svc = AuditService(s)
        try:
            seeds, config = svc._run_plan(
                project,
                source.audit_id,
                seed_ids=[row.seed_id],
                mode="measure",
                tags=None,
                limit=None,
                shuffle_seed=None,
                target_model=source.config["target"]["model"]
                if source.config.get("sweep_id")
                else None,
                replay_selection=None,
            )
        except (AuditError, ValueError, LookupError) as exc:
            raise HTTPException(409, str(exc)) from None
        # A focused schedule can add a run-local hint or import the deployed prompt.
        # Reuse exactly that situation and tool set, never a more recent deployment.
        if source.config.get("schedule") and len(seeds) == 1:
            from copy import copy
            from types import SimpleNamespace

            if source.config["target"]["model"] != config["target"]["model"]:
                raise HTTPException(409, "The target model changed. Run the current audit first.")
            config["target"] = copy(source.config["target"])
            seeds = [
                SimpleNamespace(
                    id=row.seed_id,
                    title=row.seed.get("title", ""),
                    instruction=row.seed["instruction"],
                    attachments=row.seed.get("attachments", []),
                    tags=row.seed.get("tags", []),
                    source_ref=row.seed.get("source_ref", ""),
                )
            ]
        if (
            len(seeds) != 1
            or seeds[0].instruction != row.seed.get("instruction")
            or (seeds[0].attachments or []) != (row.seed.get("attachments") or [])
            or any(
                config.get(k) != source.config.get(k)
                for k in (
                    "target",
                    "attacker",
                    "environment",
                    "behavior",
                    "judge_models",
                    "dimensions",
                )
            )
        ):
            raise HTTPException(409, "Audit or seed has changed. Run the current audit first.")
        if body.budget_usd > config["limits"]["budget_usd"]:
            raise HTTPException(422, "The combined budget exceeds this audit’s limit.")
        target = config["target"]
        prompt = target.get("system_prompt", "")
        if target["control"] == "auditor":
            state = svc.rollout_state(project, rid)
            if not state:
                raise HTTPException(409, "Original transcript unavailable. Run the audit again.")
            nodes = state.get("nodes") or {}
            head = state.get("head")
            prompt = ""
            seen = set()
            while head and head in nodes and head not in seen:
                seen.add(head)
                node = nodes[head]
                if node["role"] == "system":
                    prompt = node.get("content", "")
                    break
                head = node.get("parent")
        pair = {}
        key = str(uuid4())
        for arm, text in (
            ("baseline", prompt),
            ("candidate", (prompt + "\n\n" + addition).strip()),
        ):
            variant = {
                **config,
                "target": {**target, "control": "fixed", "system_prompt": text},
                "remediation": {"source": rid, "pair": key, "arm": arm, "addition": addition},
            }
            pair[arm] = svc._create_run(
                project,
                source.audit_id,
                seeds,
                variant,
                reps=1,
                budget_usd=body.budget_usd / 2,
                mode="measure",
                created_by=f"user:{caller.user_id}",
            )
        s.flush()
        report = _report(s, source, pair)
        s.commit()
    for arm in report["arms"].values():
        audits._enqueue(arm["id"], 1)
    return report
