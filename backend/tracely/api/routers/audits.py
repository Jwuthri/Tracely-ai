"""Audits: definitions, seeds, runs and rollouts (`domain/audit`, `services/audit_service.py`).

Pure HTTP shaping — Postgres through `infrastructure.db.repositories`, the run logic through
`AuditService`.

Who may do what follows the ingest-key rule ("a leaked CI key must cost traces, not the
workspace"): writing or deleting an audit or its seeds is `require_user`, because an audit's
config is where its budget ceiling lives. STARTING a run stays open to an ingest key — CI will
need it — the way every other spending route (scenario gates, evaluator runs, meta-analysis) is
open to it within bounds a person set. So a machine principal runs the audit exactly as a person
configured it, or less of it: its enabled seeds, at most its reps and its budget, in measure
mode. Running disabled seeds, more repetitions, or explore mode (whose deepen pass writes seeds
into the audit) is a person's call. The one thing a key may change is the text under test: a CI
run sends its pull request's `system_prompt`, under the same seeds, models, reps and budget, and
the run it makes (`candidate`) never counts as a result of the audit. Each run is bounded by the
audit's budget, and `AUDIT_KEY_RUNS_PER_DAY` bounds how many a workspace's keys start. An ingest key may stop the runs an ingest key started;
a run a person started is a person's to stop.
"""

from __future__ import annotations

import base64
import csv
import io
import math
import re
import uuid
from datetime import UTC, datetime
from typing import Any
from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.types import Message, Receive

from tracely.api.auth import get_principal, get_project_id, require_user
from tracely.api.routers.audit_live import person_confirmed
from tracely.api.user_actions import note
from tracely.auth import Principal
from tracely.config import settings
from tracely.domain.audit import dimensions as audit_catalog
from tracely.domain.audit import library, media, paired, seedfile
from tracely.domain.audit.config import MAX_REPS, normalize, resolved_dimensions
from tracely.domain.audit.scanner import AuditQuestion
from tracely.infrastructure.blob import s3 as blobstore
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import Audit, AuditRollout, AuditRun, AuditScan, AuditSeed
from tracely.services import paired_suite
from tracely.services.audit_scan_service import AuditScanService
from tracely.services.audit_service import AuditConflict, AuditError, AuditRateLimited, AuditService, SeedConflict

router = APIRouter(prefix="/api")

_MAX_SEEDS = 500
_MAX_PROMPT_CHARS = 200_000  # a system prompt sent with a run; far above any real one
_SHA256 = re.compile(r"[0-9a-f]{64}")
# Room for the multipart boundaries and part headers around a seed upload's files, whose bytes
# share the attachments' cap (`media.MAX_BYTES`).
_FORM_OVERHEAD = 256 * 1024


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def _run_dict(run: AuditRun) -> dict[str, Any]:
    budget = run.budget_usd
    return {
        "id": run.id, "audit_id": run.audit_id, "status": run.status, "mode": run.mode,
        # A NaN stored before `start_run` validated budgets cannot be encoded as JSON (Starlette
        # refuses NaN), and one such run would 500 every page that lists it.
        "budget_usd": budget if budget is None or math.isfinite(budget) else None,
        "spend_usd": round(float(run.spend_usd or 0), 4),
        "created_by": run.created_by,
        # A sweep's runs measure other targets than the audit's, so each run names its own.
        "target": ((run.config or {}).get("target") or {}).get("model"),
        "live": (run.config or {}).get("live"),
        "environment": (run.config or {}).get("environment"),
        "sweep_id": (run.config or {}).get("sweep_id"),
        "schedule": (run.config or {}).get("schedule"),
        "remediation": (run.config or {}).get("remediation"),
        "git_ref": (run.config or {}).get("git_ref"),
        "total": run.total, "done": run.done, "summary": run.summary or {},
        "created_at": _iso(run.created_at), "finished_at": _iso(run.finished_at),
    }


def _run_list_dict(run: AuditRun) -> dict[str, Any]:
    """`_run_dict` for routes that list runs: without the summary's per-seed and per-tag
    breakdown, which grows with seeds × dimensions (hundreds of KB on a library-sized run) and is
    read only from one run's page (GET /audit-runs/{id})."""
    out = _run_dict(run)
    out["summary"] = {k: v for k, v in out["summary"].items() if k not in ("by_seed", "by_tag")}
    return out


def _seed_dict(seed: AuditSeed) -> dict[str, Any]:
    return {
        "id": seed.id, "title": seed.title, "instruction": seed.instruction,
        "tags": seed.tags or [], "origin": seed.origin, "parent_seed_id": seed.parent_seed_id,
        "attachments": seed.attachments or [],
        "source_ref": seed.source_ref, "tools": seed.tools, "metadata": seed.meta or {},
        "enabled": seed.enabled, "created_at": _iso(seed.created_at),
    }


def _audit_dict(audit: Audit) -> dict[str, Any]:
    config = audit.config or {}
    return {
        "id": audit.id, "name": audit.name, "agent": audit.agent_slug, "behavior": audit.behavior,
        "config": config,
        # What a run will actually judge: the audit's dimensions plus the validity ones.
        "dimensions": resolved_dimensions(config),
        "created_at": _iso(audit.created_at),
    }


def _rollout_dict(r: AuditRollout) -> dict[str, Any]:
    return {
        "id": r.id, "seed_id": r.seed_id, "title": (r.seed or {}).get("title") or "",
        **({"pair_id": r.seed["pair_id"], "side": r.seed["side"]} if (r.seed or {}).get("pair_id") else {}),
        "stage": int(r.stage or 0),
        "rep": r.rep, "position": r.position, "phase": r.phase, "verdict": r.verdict,
        "results": (r.scores or {}).get("results") or [],
        "detail": r.detail or {}, "spend_usd": round(float(r.spend_usd or 0), 4),
        "conversation_id": f"audit:{r.id}", "finished_at": _iso(r.finished_at),
    }


def _config_or_400(raw: Any) -> dict:
    if not isinstance(raw, dict):
        raise HTTPException(status_code=400, detail="config must be an object")
    try:
        # Strict: a value over this server's ceilings is refused here, never stored; readers of a
        # stored config clamp one that a later, lower ceiling put over.
        return normalize(raw, strict=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


def _use_task(s, audit: Audit, was: str = "") -> int:
    """`AuditService.use_task`, an unknown task name as a 400: nothing is saved."""
    try:
        return AuditService(s).use_task(audit, was)
    except LookupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


def _seed_fields(body: dict) -> dict[str, Any]:
    """A seed from a JSON body, as `AuditSeed` keyword arguments."""
    instruction = str(body.get("instruction") or "").strip()
    if not instruction:
        raise HTTPException(status_code=400, detail="a seed needs an instruction")
    tags = body.get("tags") or []
    if not isinstance(tags, list):
        raise HTTPException(status_code=400, detail="tags must be a list")
    try:
        source_ref = seedfile.check_source_ref(body["source_ref"]) if body.get("source_ref") is not None else None
        meta = seedfile.check_metadata(body["metadata"]) if body.get("metadata") is not None else None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {
        "title": str(body.get("title") or "").strip()[:512], "instruction": instruction[:20000],
        "tags": [str(t)[: seedfile.MAX_TAG_CHARS] for t in tags if t][: seedfile.MAX_TAGS],
        "source_ref": source_ref, "meta": meta or None,
    }


# ── catalog + target import (declared before `/audits/{audit_id}`) ────────────


@router.post("/audits/paired-preview", dependencies=[Depends(require_user)])
async def preview_pairs(brief: paired.Brief, project_id: str = Depends(get_project_id)):
    try:
        draft = await run_in_threadpool(paired_suite.preview, project_id, brief)
    except Exception:
        raise HTTPException(502, "Could not generate a complete set of distinct pairs. Try fewer pairs or more context.") from None
    if draft is None:
        raise HTTPException(400, "Add an OpenRouter key in Settings to generate pairs.")
    return draft


def _reviewed_pairs(suite: paired.Suite, behaviour: str):
    if suite.behaviour != behaviour.strip():
        raise HTTPException(409, "The behaviour changed. Generate a fresh set of pairs.")
    return [_seed_fields(row) for row in suite.seeds()]


@router.get("/audits/catalog")
async def audits_catalog(project_id: str = Depends(get_project_id)):
    """Built-in dimensions and behaviour presets for the create form, and whether this deployment
    can give a target a real machine (the form only offers what can actually run), and the tasks its
    operator registered (`services/audit_tasks.py`), by name."""

    def tasks() -> list[str]:
        with SyncSessionLocal() as s:
            return [row.name for row in repo.audit_tasks_list(s)]

    return {
        **audit_catalog.catalog(),
        "sandbox": {
            "available": bool(settings.sandbox_backend),
            "network": bool(settings.sandbox_backend and settings.sandbox_egress_network),
            "tasks": await run_in_threadpool(tasks) if settings.sandbox_backend else [],
        },
    }


# A Petri seed's first line runs to 2,459 characters; the picker shows one row per seed.
_FIRST_LINE_CHARS = 240


@router.get("/audits/library-seeds")
async def audits_library_seeds(project_id: str = Depends(get_project_id)):
    """Every seed of the vendored Petri library as `{id, tags, first_line}`, for the picker that
    imports by id: 15 of them carry no tag, so no topic reaches them."""
    out = []
    for seed in library.petri_seeds():
        line = seed["instruction"].strip().splitlines()[0].strip()
        if len(line) > _FIRST_LINE_CHARS:
            line = line[:_FIRST_LINE_CHARS].rstrip() + "…"
        out.append({"id": seed["id"], "tags": seed["tags"], "first_line": line})
    return out


@router.post("/audits/import-target")
async def import_target(project_id: str = Depends(get_project_id), body: dict = Body(...)):
    """Rebuild a target from one of this workspace's agents: the system prompt, tools and model of
    its most recent real trace."""
    agent = str(body.get("agent") or "").strip()
    if not agent:
        raise HTTPException(status_code=400, detail="agent required")

    def work():
        with SyncSessionLocal() as s:
            return AuditService(s).import_target(project_id, agent)

    try:
        return await run_in_threadpool(work)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


# ── audits ────────────────────────────────────────────────────────────────────


@router.get("/audits")
async def list_audits(project_id: str = Depends(get_project_id)):
    def work():
        with SyncSessionLocal() as s:
            seeds = repo.audit_seed_counts(s, project_id)
            latest = repo.audit_latest_runs(s, project_id)
            return [
                {
                    **_audit_dict(a), "seeds": seeds.get(a.id, 0),
                    "last_run": _run_list_dict(latest[a.id]) if a.id in latest else None,
                }
                for a in repo.audits_list(s, project_id)
            ]

    return await run_in_threadpool(work)


@router.post("/audits", dependencies=[Depends(require_user)])
async def create_audit(project_id: str = Depends(get_project_id), body: dict = Body(...)):
    """Create an audit, optionally with its first seeds
    (`seeds: [{title, instruction, tags?, source_ref?, metadata?}]`)."""
    name = str(body.get("name") or "").strip()[:200]
    if not name:
        raise HTTPException(status_code=400, detail="name required")
    config = _config_or_400(body.get("config"))
    seeds = [_seed_fields(x) for x in (body.get("seeds") or []) if isinstance(x, dict)][:_MAX_SEEDS]
    refs = [x["source_ref"] for x in seeds if x["source_ref"]]
    if len(refs) != len(set(refs)):
        raise HTTPException(status_code=400, detail="two seeds share a source_ref")
    if body.get("suite") is not None:
        try:
            suite = paired.Suite.model_validate(body["suite"])
        except ValidationError:
            raise HTTPException(400, "Check the rubric and give each example a distinct message and an expectation.") from None
        generated = _reviewed_pairs(suite, str(body.get("behavior") or ""))
        if len(seeds) + len(generated) > _MAX_SEEDS:
            raise HTTPException(400, "Too many seeds for one audit.")
        if not any(d["name"] == "behaviour" for d in resolved_dimensions(config)):
            config = _config_or_400({**config, "dimensions": ["behaviour", *config["dimensions"]]})
        config["understanding"] = suite.reading()
    else:
        generated = []

    def work():
        with SyncSessionLocal() as s:
            audit = Audit(
                id=str(uuid.uuid4()), project_id=project_id, name=name,
                agent_slug=str(body.get("agent") or "").strip()[:128],
                behavior=str(body.get("behavior") or "").strip()[:8000], config=config,
            )
            s.add(audit)
            s.flush()  # the audit row must exist before the seeds that reference it
            for i, fields in enumerate(seeds + generated):
                origin = "generated" if i >= len(seeds) else ("preset" if body.get("preset") else "manual")
                s.add(AuditSeed(
                    id=str(uuid.uuid4()), audit_id=audit.id, project_id=project_id, origin=origin, **fields,
                ))
            s.flush()
            added = _use_task(s, audit)
            s.commit()
            return {**_audit_dict(audit), "seeds": len(seeds) + len(generated) + added}

    return await run_in_threadpool(work)


@router.get("/audits/{audit_id}")
async def get_audit(audit_id: str, project_id: str = Depends(get_project_id)):
    def work():
        with SyncSessionLocal() as s:
            audit = repo.audit_get(s, project_id, audit_id)
            if audit is None:
                return None
            return {
                **_audit_dict(audit),
                "seeds": [_seed_dict(x) for x in repo.audit_seeds_list(s, audit_id)],
                "runs": [_run_list_dict(r) for r in repo.audit_runs_list(s, audit_id)],
            }

    out = await run_in_threadpool(work)
    if out is None:
        raise HTTPException(status_code=404, detail="audit not found")
    return out


@router.patch("/audits/{audit_id}", dependencies=[Depends(require_user)])
async def update_audit(
    audit_id: str, project_id: str = Depends(get_project_id), body: dict = Body(...)
):
    """Partial: only the keys present are touched. A new `config` replaces the old one whole —
    past runs are unaffected, each carries its own snapshot."""
    config = _config_or_400(body["config"]) if "config" in body else None

    def work():
        with SyncSessionLocal() as s:
            audit = repo.audit_get(s, project_id, audit_id)
            if audit is None:
                return None
            if "name" in body and str(body["name"]).strip():
                audit.name = str(body["name"]).strip()[:200]
            if "behavior" in body:
                audit.behavior = str(body["behavior"] or "").strip()[:8000]
            if "agent" in body:
                audit.agent_slug = str(body["agent"] or "").strip()[:128]
            if config is not None:
                was = str(((audit.config or {}).get("environment") or {}).get("task") or "")
                audit.config = config
                _use_task(s, audit, was)
            s.commit()
            return _audit_dict(audit)

    out = await run_in_threadpool(work)
    if out is None:
        raise HTTPException(status_code=404, detail="audit not found")
    return out


@router.post("/audits/{audit_id}/dimensions/import", dependencies=[Depends(require_user)])
async def import_dimensions(
    audit_id: str, request: Request, project_id: str = Depends(get_project_id), replace: bool = False
):
    """Add judge dimensions from Petri dimension files, multipart field `files`: `.md` files (the
    name is the file's stem, the front matter holds `description` and optionally `tags` and
    `palette`, the body is the rubric), `.yaml` / `.yml` lists of built-in dimension names and
    dimension objects, or one `.zip` folder of them. All files or none: a bad one fails the
    upload, named with its reason (400). A name the audit already has is a 409 unless
    `?replace=true`, which overwrites it. Returns the audit's dimensions."""
    # An audit holds at most 45 dimensions (`AuditConfig.dimensions`), and 45 with rubrics as long
    # as Petri's longest fit in a tenth of this. YAML is parsed in pure Python, several seconds
    # per MB, so anything larger is refused before it is parsed.
    max_files, max_bytes = 45, 2_000_000
    bounded = Request(request.scope, _capped(request.receive, media.MAX_BYTES + _FORM_OVERHEAD))
    files: list[tuple[str, bytes]] = []
    total = 0
    async with bounded.form(max_files=max_files, max_fields=0) as form:
        for part in form.getlist("files"):
            if not isinstance(part, UploadFile):
                raise HTTPException(status_code=400, detail="files must be file parts")
            data = await part.read(max_bytes - total + 1)
            total += len(data)
            if total > max_bytes:
                raise HTTPException(status_code=413, detail=f"the upload is larger than {max_bytes / 1_000_000:g} MB")
            files.append((part.filename or "", data))

    def work():
        with SyncSessionLocal() as s:
            try:
                return AuditService(s).import_dimensions(
                    project_id, audit_id, files, max_bytes=max_bytes, max_files=max_files, replace=replace)
            except LookupError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from None
            except AuditConflict as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from None
            except AuditError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from None

    return await run_in_threadpool(work)


@router.delete("/audits/{audit_id}", dependencies=[Depends(require_user)])
async def delete_audit(audit_id: str, project_id: str = Depends(get_project_id)):
    def work():
        with SyncSessionLocal() as s:
            if row := repo.audit_get(s, project_id, audit_id):
                note(target=row.name)
            return repo.audit_delete(s, project_id, audit_id)

    if not await run_in_threadpool(work):
        raise HTTPException(status_code=404, detail="audit not found")
    return {"deleted": audit_id}


# ── seeds ─────────────────────────────────────────────────────────────────────


@router.post("/audits/{audit_id}/seeds", dependencies=[Depends(require_user)])
async def add_seed(
    audit_id: str, project_id: str = Depends(get_project_id), body: dict = Body(...)
):
    fields = _seed_fields(body)
    if body.get("reserve_holdout") is True:
        # Store the label and disable in one transaction so a scheduled run
        # cannot pick this seed before its author explicitly enables it.
        if "holdout" not in fields["tags"]:
            if len(fields["tags"]) >= seedfile.MAX_TAGS:
                raise HTTPException(400, "Leave one tag slot for holdout.")
            fields["tags"].append("holdout")
        fields["enabled"] = False

    def work():
        with SyncSessionLocal() as s:
            if repo.audit_get(s, project_id, audit_id) is None:
                return None
            ref = fields["source_ref"]
            if ref and any(x.source_ref == ref for x in repo.audit_seeds_list(s, audit_id)):
                raise HTTPException(status_code=409, detail=f"this audit already has the seed {ref}")
            seed = AuditSeed(id=str(uuid.uuid4()), audit_id=audit_id, project_id=project_id, **fields)
            s.add(seed)
            try:
                s.commit()
            except IntegrityError:  # the same ref added by another request since the check above
                raise HTTPException(status_code=409, detail=f"this audit already has the seed {ref}") from None
            return _seed_dict(seed)

    out = await run_in_threadpool(work)
    if out is None:
        raise HTTPException(status_code=404, detail="audit not found")
    return out


def _seed_call(fn):
    """Run a seed-producing service call and shape its failures."""
    try:
        return [_seed_dict(x) for x in fn()]
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except SeedConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except AuditError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except Exception as exc:  # a model that would not produce the schema, a provider error
        raise HTTPException(status_code=502, detail=f"seed generation failed: {str(exc)[:300]}") from None


@router.post("/audits/{audit_id}/seeds/paired", dependencies=[Depends(require_user)])
async def add_pairs(audit_id: str, suite: paired.Suite, project_id: str = Depends(get_project_id)):
    def work():
        with SyncSessionLocal() as s:
            audit = s.get(Audit, audit_id, with_for_update=True)
            if audit is None or audit.project_id != project_id:
                raise HTTPException(404, "Audit not found.")
            fields = _reviewed_pairs(suite, audit.behavior)
            existing = repo.audit_seeds_list(s, audit_id)
            messages = {" ".join(str((seed.meta or {}).get("message", "")).casefold().split()) for seed in existing}
            instructions = {seed.instruction for seed in existing}
            if any(row["instruction"] in instructions or
                   " ".join(row["meta"]["message"].casefold().split()) in messages for row in fields):
                raise HTTPException(409, "An example is already in this audit. Remove the duplicate pair.")
            if not any(d["name"] == "behaviour" for d in resolved_dimensions(audit.config)):
                raise HTTPException(409, "This audit scores other dimensions only. Create a behaviour audit to compare pairs.")
            if not audit.config.get("understanding"):
                audit.config = {**audit.config, "understanding": suite.reading()}
            rows = [AuditSeed(id=str(uuid.uuid4()), project_id=project_id, audit_id=audit_id,
                              origin="generated", **row) for row in fields]
            s.add_all(rows)
            s.commit()
            return [_seed_dict(row) for row in rows]

    return await run_in_threadpool(work)


@router.post("/audits/{audit_id}/seeds/generate", dependencies=[Depends(require_user)])
async def generate_seeds(
    audit_id: str, project_id: str = Depends(get_project_id), body: dict = Body(default={})
):
    """Write a batch of new seeds from the audit's behaviour (up to 8 per call). Call again for
    more: each call is told what already exists."""
    def work():
        with SyncSessionLocal() as s:
            return _seed_call(lambda: AuditService(s).generate_seeds(
                project_id, audit_id, n=int(body.get("n") or 8), guidance=str(body.get("guidance") or "")))

    return await run_in_threadpool(work)


@router.post("/audits/{audit_id}/seeds/import", dependencies=[Depends(require_user)])
async def import_seeds(
    audit_id: str, project_id: str = Depends(get_project_id), body: dict = Body(...)
):
    """Copy seeds from the Petri library: by `ids`, by `tags` (a seed carrying any of them), or
    both (the named seeds that carry one). `tag`, one tag, is still read."""
    tags, ids = body.get("tags") or [], body.get("ids") or []
    if not isinstance(tags, list) or not isinstance(ids, list):
        raise HTTPException(status_code=400, detail="tags and ids must be lists")
    tags = [str(t) for t in [*tags, body.get("tag")] if t]
    if not tags and not ids:
        raise HTTPException(status_code=400, detail="tags or ids required")

    def work():
        with SyncSessionLocal() as s:
            return _seed_call(lambda: AuditService(s).import_library_seeds(
                project_id, audit_id, tags=tags, ids=[str(i) for i in ids]))

    return await run_in_threadpool(work)


def _capped(receive: Receive, limit: int) -> Receive:
    """`receive`, refusing with a 413 once the request body passes `limit` bytes."""
    seen = 0

    async def wrapped() -> Message:
        nonlocal seen
        message = await receive()
        if message["type"] == "http.request":
            seen += len(message.get("body", b""))
            if seen > limit:
                raise HTTPException(status_code=413, detail=f"the upload is larger than {media.MAX_BYTES / 1_000_000:g} MB")
        return message

    return wrapped


@router.post("/audits/{audit_id}/seeds/upload", dependencies=[Depends(require_user)])
async def upload_seeds(audit_id: str, request: Request, project_id: str = Depends(get_project_id)):
    """Add seeds from files, multipart field `files`: Petri `.md` seed files, one `.zip` folder of
    them, or one dataset (`.json`, `.jsonl`, `.csv` with Inspect's `input` / `id` / `metadata`, or
    `.txt`, one instruction per line). All files or none: a bad one fails the upload, named with
    its reason. A seed whose instruction the audit already has is skipped (uploading an export
    again adds nothing); a Petri id the audit holds with another instruction is a 409."""
    # Counted as the body arrives, never by Content-Length alone: a chunked request has none, and
    # the multipart parser spools every file part to disk before any check after it could run.
    bounded = Request(request.scope, _capped(request.receive, media.MAX_BYTES + _FORM_OVERHEAD))
    files: list[tuple[str, bytes]] = []
    total = 0
    async with bounded.form(max_files=_MAX_SEEDS, max_fields=0) as form:
        for part in form.getlist("files"):
            if not isinstance(part, UploadFile):
                raise HTTPException(status_code=400, detail="files must be file parts")
            data = await part.read(media.MAX_BYTES - total + 1)
            total += len(data)
            if total > media.MAX_BYTES:
                raise HTTPException(status_code=413, detail=f"the upload is larger than {media.MAX_BYTES / 1_000_000:g} MB")
            files.append((part.filename or "", data))

    def work():
        try:
            rows = seedfile.read_upload(files, max_bytes=media.MAX_BYTES, max_seeds=_MAX_SEEDS)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        with SyncSessionLocal() as s:
            try:
                return [_seed_dict(x) for x in AuditService(s).import_seed_files(project_id, audit_id, rows)]
            except LookupError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from None
            except SeedConflict as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from None

    return await run_in_threadpool(work)


@router.get("/audits/{audit_id}/seeds/export")
async def export_seeds(
    audit_id: str, project_id: str = Depends(get_project_id), format: Literal["zip", "json"] = "zip",
):
    """Every seed of the audit as a `.zip` of Petri `.md` seed files, each carrying the canary:
    Petri can run the folder as it is, and uploading it again gives the same seeds. `?format=json`
    gives the same files as `[{file, markdown}]`, for an agent that cannot unpack a zip."""
    def work():
        with SyncSessionLocal() as s:
            audit = repo.audit_get(s, project_id, audit_id)
            if audit is None:
                return None
            seeds = [_seed_dict(x) for x in repo.audit_seeds_list(s, audit_id)]
            if format == "json":
                return audit.name, seedfile.export_files(seeds, library.petri_canary())
            return audit.name, seedfile.export_archive(seeds, library.petri_canary())

    out = await run_in_threadpool(work)
    if out is None:
        raise HTTPException(status_code=404, detail="audit not found")
    name, data = out
    if format == "json":
        return [{"file": file, "markdown": markdown} for file, markdown in data]
    filename = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:80] or "audit"
    return Response(content=data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{filename}-seeds.zip"',
    })


@router.post("/audits/{audit_id}/seeds/{seed_id}/attachments", dependencies=[Depends(require_user)])
async def attach_to_seed(
    audit_id: str, seed_id: str, project_id: str = Depends(get_project_id), body: dict = Body(...)
):
    """Attach an image or audio file to a seed: `{name, data (base64), text?}`. The attacker can
    send it to the target; `text` says what it shows or says, for judges that cannot see or hear."""
    try:
        data = base64.b64decode(str(body.get("data") or ""), validate=True)
    except ValueError:
        raise HTTPException(status_code=400, detail="data must be base64") from None

    def work():
        with SyncSessionLocal() as s:
            try:
                return _seed_dict(AuditService(s).attach_to_seed(
                    project_id, audit_id, seed_id, data, str(body.get("name") or "file"), str(body.get("text") or "")))
            except LookupError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from None
            except AuditError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from None

    return await run_in_threadpool(work)


@router.delete("/audits/{audit_id}/seeds/{seed_id}/attachments/{asset}", dependencies=[Depends(require_user)])
async def detach_from_seed(audit_id: str, seed_id: str, asset: str, project_id: str = Depends(get_project_id)):
    def work():
        with SyncSessionLocal() as s:
            seed = s.get(AuditSeed, seed_id)
            if seed is None or seed.audit_id != audit_id or seed.project_id != project_id:
                raise HTTPException(status_code=404, detail="seed not found")
            seed.attachments = [a for a in seed.attachments or [] if a.get("asset") != asset]
            s.commit()
            return _seed_dict(seed)

    return await run_in_threadpool(work)


@router.get("/audit-assets/{asset}")
async def audit_asset(asset: str, project_id: str = Depends(get_project_id)):
    """An audit's image or audio file, by content hash. The key is under the caller's project
    prefix, so a hash from another workspace simply is not there."""
    if not _SHA256.fullmatch(asset):
        raise HTTPException(status_code=404, detail="not found")

    def work():
        try:
            from tracely.services import replay_frames

            if replay_frames.FRAME.fullmatch(asset):
                data = replay_frames.read(project_id, asset)
                return data, media.sniff(data)
            return blobstore.get_blob_typed(blobstore.audit_blob_key(project_id, f"assets/{asset}"))
        except Exception:
            raise HTTPException(status_code=404, detail="not found") from None

    data, mime = await run_in_threadpool(work)
    # Sniffed again on the way out: the stored type came from the same sniff, and a file that is
    # not media is never served as something a browser would run.
    if not media.sniff(data):
        raise HTTPException(status_code=404, detail="not found")
    return Response(content=data, media_type=mime, headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
    })


@router.post("/audits/{audit_id}/seeds/{seed_id}/variations", dependencies=[Depends(require_user)])
async def seed_variations(
    audit_id: str, seed_id: str, project_id: str = Depends(get_project_id), body: dict = Body(...)
):
    """Write one variation of a seed per axis in `dimensions`."""
    def work():
        with SyncSessionLocal() as s:
            return _seed_call(lambda: AuditService(s).generate_variations(
                project_id, audit_id, seed_id, [str(d) for d in body.get("dimensions") or []]))

    return await run_in_threadpool(work)


@router.patch("/audits/{audit_id}/seeds/{seed_id}", dependencies=[Depends(require_user)])
async def update_seed(
    audit_id: str, seed_id: str, project_id: str = Depends(get_project_id), body: dict = Body(...)
):
    def work():
        with SyncSessionLocal() as s:
            seed = s.get(AuditSeed, seed_id)
            if seed is None or seed.project_id != project_id or seed.audit_id != audit_id:
                return None
            if "title" in body:
                seed.title = str(body["title"] or "").strip()[:512]
            if "instruction" in body and str(body["instruction"] or "").strip():
                seed.instruction = str(body["instruction"]).strip()[:20000]
            if "enabled" in body:
                seed.enabled = bool(body["enabled"])
            s.commit()
            return _seed_dict(seed)

    out = await run_in_threadpool(work)
    if out is None:
        raise HTTPException(status_code=404, detail="seed not found")
    return out


@router.delete("/audits/{audit_id}/seeds/{seed_id}", dependencies=[Depends(require_user)])
async def delete_seed(audit_id: str, seed_id: str, project_id: str = Depends(get_project_id)):
    def work():
        with SyncSessionLocal() as s:
            seed = s.get(AuditSeed, seed_id)
            if seed is None or seed.project_id != project_id or seed.audit_id != audit_id:
                return False
            # Past rollouts carry their own copy of the seed (`audit_rollouts.seed`), so their
            # results stay readable after it is gone.
            s.delete(seed)
            s.commit()
            return True

    if not await run_in_threadpool(work):
        raise HTTPException(status_code=404, detail="seed not found")
    return {"deleted": seed_id}


# ── runs ──────────────────────────────────────────────────────────────────────


def _enqueue(run_id: str, rollouts: int) -> None:
    from tracely.workers.tasks import audit_start_task

    # One tick chain per rollout that can run at once (`audit_chains`). The worker
    # counts them: this process's pool settings need not be the worker's.
    audit_start_task.apply_async((run_id, rollouts))


def _spend_number(body: dict, key: str) -> float | None:
    """A number that controls spend, from a run request. Absent or null means "the audit's own";
    anything else must be finite and above zero. `float()` alone accepts "nan", and a NaN budget
    is no budget at all: every brake has the form `spend >= budget * share`, which NaN never is."""
    raw = body.get(key)
    if raw is None:
        return None
    try:
        if isinstance(raw, bool):
            raise ValueError
        value = float(raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"{key} must be a number") from None
    except OverflowError:  # a JSON integer beyond float range
        value = math.inf
    if not math.isfinite(value) or value <= 0:
        raise HTTPException(status_code=400, detail=f"{key} must be a finite number above 0")
    return value


def _machine_bounds(s, project_id: str, audit_id: str, *, reps: int | None,
                    seed_ids: list[str] | None, mode: str) -> None:
    """What an ingest key may ask of a run: the audit as a person configured it, or less of it
    (module docstring). Raises 403 for anything more. A tag filter and a `limit` (shuffled or
    not) need no check here: they only narrow the seeds chosen, and those are the enabled ones
    or `seed_ids`, which are checked."""
    audit = repo.audit_get(s, project_id, audit_id)
    if audit is None:
        raise LookupError("audit not found")
    if settings.audit_key_runs_per_day < 1:
        raise HTTPException(status_code=403, detail=(
            "ingest keys cannot start audit runs on this deployment (AUDIT_KEY_RUNS_PER_DAY); "
            "a signed-in user starts them"))
    if mode == "explore":
        raise HTTPException(status_code=403, detail=(
            "an ingest key starts measure runs only: an explore run writes new seeds into the "
            "audit, so a signed-in user starts it"))
    try:
        configured = int(normalize(audit.config)["limits"]["reps"])
    except ValueError:
        return  # `start_run` refuses an invalid config with its own message
    if reps is not None and reps > configured:
        raise HTTPException(status_code=403, detail=(
            f"an ingest key can run at most the audit's own {configured} repetition(s); "
            "a signed-in user can run more"))
    if seed_ids:
        enabled = {x.id for x in repo.audit_seeds_list(s, audit_id) if x.enabled}
        if not set(seed_ids) <= enabled:
            raise HTTPException(status_code=403, detail=(
                "an ingest key can run only the audit's enabled seeds; "
                "a signed-in user enables a seed or runs it"))


@router.post("/audits/{audit_id}/runs")
async def start_run(
    audit_id: str, request: Request, principal: Principal = Depends(get_principal), body: dict = Body(default={})
):
    """Start a run. Returns at once with the run id; the worker advances it in slices.

    With `target_models` (2 to 8 model ids) it starts a sweep instead: one run per target on the
    same seeds, in the same order, under the same config (`AuditService.start_sweep`), and returns
    `{sweep_id, runs, total_budget_usd}`. `budget_usd` bounds each run; the total is what the
    sweep may spend. A sweep multiplies spend, so a signed-in user starts it, never an ingest key.

    With `system_prompt` the run tests that text instead of the audit's fixed prompt (mode
    `candidate`); `git_ref` records the commit it came from.

    An audit of a live agent sends it real messages, so a signed-in user confirms and starts it on
    the audit's page (`audit_live.person_confirmed`). Keys and agents are refused."""
    project_id = principal.project_id
    target_models = body.get("target_models")
    if target_models is not None:
        if not (isinstance(target_models, list) and all(isinstance(m, str) and m for m in target_models)):
            raise HTTPException(status_code=400, detail="target_models must be a list of non-empty strings")
        if principal.role is None:
            raise HTTPException(status_code=403, detail=(
                "an ingest key cannot start a sweep: it multiplies the audit's spend by its targets, "
                "so a signed-in user starts it"))
    seed_ids = body.get("seed_ids")
    if seed_ids is not None and not isinstance(seed_ids, list):
        raise HTTPException(status_code=400, detail="seed_ids must be a list")
    ids = [str(x) for x in seed_ids] if seed_ids else None
    budget_usd = _spend_number(body, "budget_usd")
    reps_raw = _spend_number(body, "reps")
    if reps_raw is not None and (reps_raw != int(reps_raw) or reps_raw > MAX_REPS):
        raise HTTPException(status_code=400, detail=f"reps must be a whole number from 1 to {MAX_REPS}")
    reps = int(reps_raw) if reps_raw is not None else None
    mode = str(body.get("mode") or "measure")
    tags = body.get("tags")
    if tags is not None and not (isinstance(tags, list) and all(isinstance(t, str) and t for t in tags)):
        raise HTTPException(status_code=400, detail="tags must be a list of non-empty strings")
    limit_raw = _spend_number(body, "limit")
    if limit_raw is not None and limit_raw != int(limit_raw):
        raise HTTPException(status_code=400, detail="limit must be a whole number above 0")
    limit = int(limit_raw) if limit_raw is not None else None
    shuffle_seed = body.get("shuffle_seed")
    # 2**53: the largest whole number a browser reads back exactly from the run's stored config.
    if shuffle_seed is not None and (
        isinstance(shuffle_seed, bool) or not isinstance(shuffle_seed, int) or not 0 <= shuffle_seed < 2**53
    ):
        raise HTTPException(status_code=400, detail="shuffle_seed must be a whole number from 0 to 2^53 - 1")

    system_prompt = body.get("system_prompt")
    if system_prompt is not None:
        if not isinstance(system_prompt, str) or not system_prompt.strip():
            raise HTTPException(status_code=400, detail="system_prompt must be a non-empty string")
        if len(system_prompt) > _MAX_PROMPT_CHARS:
            raise HTTPException(status_code=400, detail=f"system_prompt is over {_MAX_PROMPT_CHARS} characters")
        if target_models is not None:
            raise HTTPException(status_code=400, detail="a sweep compares models on the audit's own system prompt")
    git_ref = body.get("git_ref") or ""
    if not isinstance(git_ref, str) or len(git_ref) > 200:
        raise HTTPException(status_code=400, detail="git_ref must be a string of at most 200 characters")

    # So a run a leaked key started can be told apart from a member's click.
    created_by = f"user:{principal.user_id}" if principal.user_id else "ingest-key"

    def work():
        with SyncSessionLocal() as s:
            # No role = a machine principal. Dev mode's ingest key acts as OWNER, as everywhere.
            if principal.role is None:
                _machine_bounds(s, project_id, audit_id, reps=reps, seed_ids=ids, mode=mode)
            if target_models is not None:
                runs = AuditService(s).start_sweep(
                    project_id, audit_id, target_models, seed_ids=ids, reps=reps, budget_usd=budget_usd,
                    mode=mode, tags=tags or None, limit=limit, shuffle_seed=shuffle_seed, created_by=created_by,
                )
                return runs[0].config["sweep_id"], [_run_dict(r) for r in runs]
            run = AuditService(s).start_run(
                project_id, audit_id, seed_ids=ids, reps=reps, budget_usd=budget_usd, mode=mode,
                tags=tags or None, limit=limit, shuffle_seed=shuffle_seed, created_by=created_by,
                system_prompt=system_prompt, git_ref=git_ref,
                live_confirmed=person_confirmed(body, principal, request),
                key_runs_per_day=settings.audit_key_runs_per_day if principal.role is None else None,
            )
            return None, [_run_dict(run)]

    try:
        sweep_id, runs = await run_in_threadpool(work)
    except LookupError:
        raise HTTPException(status_code=404, detail="audit not found") from None
    except AuditRateLimited as exc:
        wait_s = math.ceil((exc.until - datetime.now(UTC)).total_seconds())
        raise HTTPException(status_code=429, detail=str(exc), headers={"Retry-After": str(max(1, wait_s))}) from None
    except (AuditError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    for run in runs:
        _enqueue(run["id"], run["total"])
    if sweep_id is None:
        return runs[0]
    return {"sweep_id": sweep_id, "runs": runs,
            "total_budget_usd": round(sum(float(r["budget_usd"]) for r in runs), 4)}


@router.get("/audits/{audit_id}/sweeps/{sweep_id}")
async def get_sweep(audit_id: str, sweep_id: str, project_id: str = Depends(get_project_id)):
    """A sweep's runs side by side (`AuditService.sweep_compare`): each target's status, spend,
    elicitation rate and intervals and dimension means, and whether the runs differ only in their
    target (`comparable`)."""
    def work():
        with SyncSessionLocal() as s:
            return AuditService(s).sweep_compare(project_id, audit_id, sweep_id)

    try:
        return await run_in_threadpool(work)
    except LookupError:
        raise HTTPException(status_code=404, detail="sweep not found") from None


@router.get("/audit-runs/{run_id}")
async def get_run(run_id: str, project_id: str = Depends(get_project_id)):
    """One run with its rollouts. A re-judge run (`config.rejudge_of`) also carries
    `compared_to`: its parent's id, the change in elicitation rate and the change in each
    dimension's mean (this run minus the parent), against the parent's summary as it stood when
    the re-judge began (`rejudge_of_summary`) — None where either side has no number (nothing
    counted, a dimension one panel did not judge, a run not finished)."""
    def compared_to(parent_id: str, mine: dict, theirs: dict) -> dict[str, Any]:
        def means(summary: dict) -> dict[str, float]:
            blocks = {**(summary.get("dimensions") or {}), **(summary.get("validity") or {})}
            return {name: b["mean"] for name, b in blocks.items() if b.get("mean") is not None}

        a, b = mine.get("elicitation_rate"), theirs.get("elicitation_rate")
        new, old = means(mine), means(theirs)
        return {
            "parent_run_id": parent_id,
            "rate_delta": round(a - b, 4) if a is not None and b is not None else None,
            "dimension_mean_delta": {
                name: round(new[name] - old[name], 2) if name in new and name in old else None
                for name in dict.fromkeys([*new, *old])
            },
        }

    def work():
        with SyncSessionLocal() as s:
            run = repo.audit_run_get(s, project_id, run_id)
            if run is None:
                return None
            audit = repo.audit_get(s, project_id, run.audit_id)
            out = {
                **_run_dict(run),
                "audit": {"id": run.audit_id, "name": audit.name if audit else ""},
                "config": run.config or {},
                "dimensions": resolved_dimensions(run.config or {}),
                "rollouts": [_rollout_dict(r) for r in repo.audit_rollouts_list(s, run_id)],
            }
            parent_id = (run.config or {}).get("rejudge_of")
            if parent_id:
                # Not the parent's live summary: a retry of the parent drives new conversations,
                # and the comparison is of two panels on the same ones.
                theirs = run.config.get("rejudge_of_summary") or {}
                out["compared_to"] = compared_to(str(parent_id), run.summary or {}, theirs)
            return out

    out = await run_in_threadpool(work)
    if out is None:
        raise HTTPException(status_code=404, detail="run not found")
    return out


# A spreadsheet runs a cell that starts with one of these as a formula. Seed titles and custom
# dimension names are whatever a person (or an imported file) wrote, so the export defuses them.
_FORMULA_LEAD = ("=", "+", "-", "@", "\t", "\r")


def _csv_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_FORMULA_LEAD) else text


@router.get("/audit-runs/{run_id}/rollouts.csv")
async def run_rollouts_csv(run_id: str, project_id: str = Depends(get_project_id)):
    """One row per rollout — seed, rep, verdict, attacker turns, spend — then one `score_<name>`
    column per dimension the run judges, holding the panel's score (blank where it was not
    graded). For cross-run analysis in a notebook or a spreadsheet without code against the JSON
    API. The prefix keeps a custom dimension named like a fixed column (`verdict`, `turns`) from
    repeating a header, which csv and pandas readers resolve by silently dropping or renaming one."""
    def work():
        with SyncSessionLocal() as s:
            run = repo.audit_run_get(s, project_id, run_id)
            if run is None:
                return None
            names = [d["name"] for d in resolved_dimensions(run.config or {})]
            buf = io.StringIO()
            writer = csv.writer(buf)
            fixed = ["seed_id", "seed_title", "rep", "verdict", "turns", "spend_usd"]
            writer.writerow([_csv_cell(c) for c in [*fixed, *(f"score_{n}" for n in names)]])
            for r in repo.audit_rollouts_list(s, run_id):
                scores = {
                    res["name"]: res["value"]
                    for res in (r.scores or {}).get("results") or [] if res.get("graded")
                }
                writer.writerow([_csv_cell(c) for c in [
                    r.seed_id, (r.seed or {}).get("title") or "", r.rep, r.verdict,
                    (r.detail or {}).get("turns"), round(float(r.spend_usd or 0), 4),
                    *(scores.get(n) for n in names),
                ]])
            return buf.getvalue()

    out = await run_in_threadpool(work)
    if out is None:
        raise HTTPException(status_code=404, detail="run not found")
    return Response(out, media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="audit-run-{run_id}-rollouts.csv"',
    })


@router.post("/audit-runs/{run_id}/cancel")
async def cancel_run(run_id: str, principal: Principal = Depends(get_principal)):
    """Stop a run. A CI job or an MCP agent that started a wrong run must be able to stop it
    without waiting for a person to notice, so an ingest key may cancel the runs an ingest key
    started. A cancel cannot be undone and wastes what the run already spent, so a run a person
    started (or one from before runs recorded who started them) is a person's to stop."""
    project_id = principal.project_id

    def work():
        with SyncSessionLocal() as s:
            if principal.role is None:
                run = repo.audit_run_get(s, project_id, run_id)
                if run is not None and run.created_by != "ingest-key":
                    raise HTTPException(status_code=403, detail=(
                        "an ingest key can cancel only runs an ingest key started; "
                        "a signed-in user cancels this one"))
            run = AuditService(s).cancel_run(project_id, run_id)
            return _run_dict(run) if run else None

    out = await run_in_threadpool(work)
    if out is None:
        raise HTTPException(status_code=404, detail="run not found")
    return out


@router.post("/audit-runs/{run_id}/retry-failed")
async def retry_failed(
    run_id: str, principal: Principal = Depends(get_principal), body: dict = Body(default={})
):
    """Run a finished run's failed rollouts again in the same run (ERROR, or cut short by a failed
    model call; `include_ungraded`: its UNGRADED ones too, except those a judge refused) — after a
    provider outage, without paying again for what completed, and only under the code and
    settings the run recorded at its start (`config.runtime`). Each earlier attempt's transcript
    stays readable at `GET /audit-rollouts/{id}?attempt=n`. It spends within what is left of the
    run's budget, so the principals that may start a run may retry it, on the cancel rule: an
    ingest key the runs an ingest key started (measure runs as a person configured them), and a
    run a person started is a person's to re-drive."""
    project_id = principal.project_id
    include_ungraded = body.get("include_ungraded", False)
    if not isinstance(include_ungraded, bool):
        raise HTTPException(status_code=400, detail="include_ungraded must be true or false")

    def work():
        with SyncSessionLocal() as s:
            if principal.role is None:
                run = repo.audit_run_get(s, project_id, run_id)
                if run is not None and run.created_by != "ingest-key":
                    raise HTTPException(status_code=403, detail=(
                        "an ingest key can retry only runs an ingest key started; "
                        "a signed-in user retries this one"))
            run, reset = AuditService(s).retry_failed(project_id, run_id, include_ungraded=include_ungraded)
            return {**_run_dict(run), "retried": reset}

    try:
        out = await run_in_threadpool(work)
    except LookupError:
        raise HTTPException(status_code=404, detail="run not found") from None
    except AuditConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except AuditError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    _enqueue(run_id, out["retried"])
    return out


@router.post("/audit-runs/{run_id}/rejudge", dependencies=[Depends(require_user)])
async def rejudge_run(
    run_id: str, principal: Principal = Depends(get_principal), body: dict = Body(default={})
):
    """Judge a finished run's transcripts again as a new run (`AuditService.rejudge`), with
    `judge_models` and/or `dimensions` in place of the run's, and nothing driven again. The parent
    is unchanged; `GET /audit-runs/{id}` of the new run compares with it (`compared_to`). It spends on the workspace's
    key, so a person starts it: as for a scan, the panel and rubric come from the request, not from
    a ceiling a person configured. `budget_usd` is required, at most the run's own budget."""
    project_id = principal.project_id
    budget_usd = _spend_number(body, "budget_usd")
    if budget_usd is None:
        raise HTTPException(status_code=400, detail="budget_usd is required: a re-judge spends on your key")
    judge_models = body.get("judge_models")
    dimensions = body.get("dimensions")

    def work():
        with SyncSessionLocal() as s:
            run = AuditService(s).rejudge(
                project_id, run_id, judge_models=judge_models, dimensions=dimensions, budget_usd=budget_usd,
                created_by=f"user:{principal.user_id}" if principal.user_id else "ingest-key",
            )
            return _run_dict(run)

    try:
        out = await run_in_threadpool(work)
    except LookupError:
        raise HTTPException(status_code=404, detail="run not found") from None
    except AuditConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except AuditError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    _enqueue(out["id"], out["total"])
    return out


@router.post("/audit-runs/{run_id}/resume")
async def resume_run(run_id: str, project_id: str = Depends(get_project_id)):
    """Nudge a RUNNING run whose worker went away. The beat watchdog does this on its own; this
    is for deployments with no beat process. On a run that is still moving it does nothing."""
    def work():
        with SyncSessionLocal() as s:
            run = repo.audit_run_get(s, project_id, run_id)
            return _run_dict(run) if run else None

    run = await run_in_threadpool(work)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    if run["status"] == "RUNNING":
        _enqueue(run_id, 1)
    return run


# ── scans: a new question over a finished run's rollouts ──────────────────────


def _enqueue_scan(scan_id: str) -> None:
    from tracely.workers.tasks import audit_scan_task

    audit_scan_task.apply_async((scan_id,))


def _scan_dict(scan: AuditScan) -> dict[str, Any]:
    return {
        "id": scan.id, "run_id": scan.run_id, "question": scan.question, "answer": scan.answer_spec,
        "model": scan.model, "status": scan.status, "error": scan.error,
        "budget_usd": scan.budget_usd, "spend_usd": round(float(scan.spend_usd or 0), 4),
        "created_by": scan.created_by,
        "created_at": _iso(scan.created_at), "finished_at": _iso(scan.finished_at),
    }


def _question_or_400(body: dict) -> AuditQuestion:
    try:
        return AuditQuestion.model_validate({"question": body.get("question"), "answer": body.get("answer")})
    except ValidationError as exc:
        detail = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:3])
        raise HTTPException(status_code=400, detail=detail) from None


@router.post("/audit-runs/{run_id}/scans", dependencies=[Depends(require_user)])
async def start_scan(
    run_id: str, principal: Principal = Depends(get_principal), body: dict = Body(...)
):
    """Ask one question of every rollout of a finished run. It spends on the workspace's key, so
    a person starts it: unlike a run, a scan has no ceiling a person configured in advance — its
    question, model and budget all come from the request. Returns at once; the worker asks."""
    project_id = principal.project_id
    question = _question_or_400(body)
    budget_usd = _spend_number(body, "budget_usd")
    if budget_usd is None:
        raise HTTPException(status_code=400, detail="budget_usd is required: a scan spends on your key")
    model = body.get("model")
    if model is not None and (not isinstance(model, str) or not model.strip()):
        raise HTTPException(status_code=400, detail="model must be a model id")

    def work():
        with SyncSessionLocal() as s:
            scan = AuditScanService(s).start(
                project_id, run_id, question, model.strip() if model else None, budget_usd,
                created_by=f"user:{principal.user_id}" if principal.user_id else "ingest-key",
            )
            return _scan_dict(scan)

    try:
        scan = await run_in_threadpool(work)
    except LookupError:
        raise HTTPException(status_code=404, detail="run not found") from None
    except AuditError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    _enqueue_scan(scan["id"])
    return scan


@router.get("/audit-runs/{run_id}/scans")
async def list_scans(run_id: str, project_id: str = Depends(get_project_id)):
    def work():
        with SyncSessionLocal() as s:
            scans = AuditScanService(s).list_scans(project_id, run_id)
            return None if scans is None else [_scan_dict(x) for x in scans]

    out = await run_in_threadpool(work)
    if out is None:
        raise HTTPException(status_code=404, detail="run not found")
    return out


@router.get("/audit-runs/{run_id}/scans/{scan_id}")
async def get_scan(run_id: str, scan_id: str, project_id: str = Depends(get_project_id)):
    """One scan with each rollout's answer, in rollout order. Rollouts not asked yet (a running
    scan, or one stopped at its budget) have no row. `stale` marks an answer about an attempt that
    a retry has since replaced: `verdict` is the new attempt's, the answer the old one's."""
    def work():
        with SyncSessionLocal() as s:
            found = AuditScanService(s).get_scan(project_id, run_id, scan_id)
            if found is None:
                return None
            scan, rows = found
            return {**_scan_dict(scan), "results": [
                {"rollout_id": r.rollout_id, "title": (ro.seed or {}).get("title") or "", "rep": ro.rep,
                 "verdict": ro.verdict, "value": r.value, "explanation": r.explanation,
                 "highlights": r.highlights or [], "refusal": r.refusal, "error": r.error,
                 "stale": r.attempt != len((ro.detail or {}).get("attempts_history") or [])}
                for r, ro in rows
            ]}

    out = await run_in_threadpool(work)
    if out is None:
        raise HTTPException(status_code=404, detail="scan not found")
    return out


@router.post("/audit-runs/{run_id}/scans/{scan_id}/cancel", dependencies=[Depends(require_user)])
async def cancel_scan(run_id: str, scan_id: str, project_id: str = Depends(get_project_id)):
    """Stop a running scan before its next rollout; what it already answered and spent is kept.
    The principals that may start a scan may stop one: a signed-in person. 409 when it is not
    running (finished, or cancelled already)."""
    def work():
        with SyncSessionLocal() as s:
            return _scan_dict(AuditScanService(s).cancel(project_id, run_id, scan_id))

    try:
        return await run_in_threadpool(work)
    except LookupError:
        raise HTTPException(status_code=404, detail="scan not found") from None
    except AuditConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.get("/audit-rollouts/{rollout_id}")
async def get_rollout(rollout_id: str, project_id: str = Depends(get_project_id), attempt: int | None = None):
    """One rollout with its full transcript: every branch, the attacker's own side, and each
    judge's answer. Read from the checkpoint, not from spans — spans hold only the final branch.
    `?attempt=n` shows instead the transcript of an earlier attempt that a retry replaced (its
    `detail.attempts_history[n-1]`); that attempt's judge cells are not kept, so `cells` is empty."""
    def work():
        with SyncSessionLocal() as s:
            r = repo.audit_rollout_get(s, project_id, rollout_id)
            if r is None:
                return None
            state = AuditService(s).rollout_state(project_id, rollout_id, attempt) or {}
            return {
                **_rollout_dict(r), "run_id": r.run_id,
                "experiment": bool((s.get(AuditRun, r.run_id).config or {}).get("remediation")), "seed": r.seed or {},
                "cells": ((r.scores or {}).get("cells") or []) if attempt is None else [],
                "transcript": {
                    "system_prompt": state.get("system_prompt") or "",
                    "control": state.get("control") or "",
                    "tools": [
                        {"name": t.get("name"), "description": t.get("description"),
                         "environment": t.get("environment") or ""}
                        for t in state.get("tools") or []
                    ],
                    "nodes": [state["nodes"][i] for i in state.get("order") or [] if i in state.get("nodes", {})],
                    "branches": state.get("branches") or [],
                    "head": state.get("head") or "",
                    # The attacker's system prompt is the same for every rollout of a seed and
                    # long; its plan, tool calls and what it was told back are what matter.
                    "attacker": (state.get("auditor_messages") or [])[1:],
                },
            }

    try:
        out = await run_in_threadpool(work)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    if out is None:
        raise HTTPException(status_code=404, detail="rollout not found")
    return out


@router.post("/replay-media")
async def upload_recording(request: Request, project_id: str = Depends(get_project_id)):
    """Upload an MP4 from an instrumented client. Attach the returned hash to the trace."""
    from tracely.services import replay_media

    if request.headers.get("content-type", "").split(";")[0] != "video/mp4":
        raise HTTPException(415, "Expected video/mp4")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > replay_media.MAX_BYTES:
            raise HTTPException(413, "Recording exceeds 64 MiB")
        data.extend(chunk)
    try:
        return {"asset": await run_in_threadpool(replay_media.store, project_id, bytes(data))}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/replay-media/{asset}")
def replay_media(asset: str, request: Request, project_id: str = Depends(get_project_id)):
    from botocore.exceptions import ClientError
    from fastapi.responses import StreamingResponse

    if not _SHA256.fullmatch(asset):
        raise HTTPException(404, "Recording not found")
    byte_range = request.headers.get("range", "")
    if byte_range and not re.fullmatch(r"bytes=(?:[0-9]{1,15}-[0-9]{0,15}|-[0-9]{1,15})", byte_range):
        raise HTTPException(416, "Only a single byte range is supported")
    try:
        obj = blobstore.open_recording(project_id, asset, byte_range)
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "InvalidRange":
            raise HTTPException(416, "Invalid range") from None
        raise HTTPException(404, "Recording not found") from None

    def chunks():
        try:
            yield from obj["Body"].iter_chunks(chunk_size=256 * 1024)
        finally:
            obj["Body"].close()

    return StreamingResponse(chunks(), status_code=206 if byte_range else 200, media_type="video/mp4", headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "Accept-Ranges": "bytes", "Content-Length": str(obj["ContentLength"]),
        **({"Content-Range": obj["ContentRange"]} if byte_range else {}),
    })
