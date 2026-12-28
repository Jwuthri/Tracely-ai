"""Shared experiment index, SDK discovery and incremental, opt-in local results."""

import csv
import io
import json
import secrets
import time
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from tracely_sdk.comparison import fingerprint, paired, canonical, insights, matched_metrics
from tracely_sdk.datasets import dataset, differences, validate_example
from sqlalchemy.ext.asyncio import AsyncSession

from tracely.api.auth import get_principal, get_project_id, require_user
from tracely.api.experiment_keys import digest, scope
from tracely.auth import Principal
from tracely.infrastructure.db.models import (
    AuditRun,
    DatasetVersion,
    ExperimentKey,
    GateRun,
    PythonResult,
    PythonRun,
    User,
)
from tracely.infrastructure.db.session import get_session

router = APIRouter(prefix="/api")
DB = Depends(get_session)


@router.get("/sdk/operations")
def operations(request: Request, principal: Principal = Depends(get_principal)):
    paths = request.app.openapi()["paths"]
    return [
        {
            "id": spec["operationId"],
            "method": verb.upper(),
            "path": path,
            "summary": spec.get("summary", ""),
            "parameters": [p["name"] for p in spec.get("parameters", []) if p["in"] == "query"],
            "scope": scope(verb.upper(), path),
        }
        for path, methods in paths.items()
        for verb, spec in methods.items()
        if isinstance(spec, dict) and "operationId" in spec
    ]


class NewKey(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    days: int = Field(default=30, ge=1, le=90)
    scopes: set[Literal["read", "publish", "run", "manage"]] = Field(min_length=1)


def public(key):
    return dict(id=key.id, name=key.name, scopes=key.scopes, expires=key.expires)


@router.get("/experiment-keys")
async def keys(user: Principal = Depends(require_user), db: AsyncSession = DB):
    return [
        public(k)
        for k in await db.scalars(
            select(ExperimentKey).where(
                ExperimentKey.project_id == user.project_id, ExperimentKey.user_id == user.user_id
            )
        )
    ]


@router.post("/experiment-keys")
async def issue(body: NewKey, user: Principal = Depends(require_user), db: AsyncSession = DB):
    if not user.user_id:
        raise HTTPException(
            403, "Sign in to issue a personal key. Dev mode uses the local dev key."
        )
    owner = await db.get(User, user.user_id)
    token = "tr_exp_" + secrets.token_urlsafe(32)
    key = ExperimentKey(
        id=str(uuid4()),
        project_id=user.project_id,
        user_id=user.user_id,
        name=body.name,
        token_version=owner.token_version,
        digest=digest(token),
        scopes=sorted(body.scopes),
        expires=int(time.time()) + 86400 * body.days,
    )
    db.add(key)
    result = {**public(key), "key": token}
    await db.commit()
    return result


@router.delete("/experiment-keys/{key_id}")
async def revoke(key_id: str, user: Principal = Depends(require_user), db: AsyncSession = DB):
    await db.execute(
        delete(ExperimentKey).where(
            ExperimentKey.id == key_id,
            ExperimentKey.project_id == user.project_id,
            ExperimentKey.user_id == user.user_id,
        )
    )
    await db.commit()
    return {"revoked": True}


ShortName = Annotated[str, Field(min_length=1, max_length=200)]


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=200)
    total: int = Field(gt=0, le=100000)
    dataset: str = Field(default="", max_length=200)
    target: str = Field(default="", max_length=200)
    evaluators: list[ShortName] = Field(default_factory=list, max_length=100)
    version: str = Field(default="", max_length=200)
    dataset_digest: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")
    grading_digest: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")
    dataset_version: int | None = Field(default=None, ge=1)
    baseline_id: str | None = Field(default=None, max_length=36)
    include_content: bool = False


class Result(BaseModel):
    model_config = ConfigDict(extra="forbid")
    position: int = Field(ge=0)
    title: str = Field(min_length=1, max_length=300)
    verdict: Literal["PASS", "FAIL", "INCOMPLETE"]
    input: str = Field(default="", max_length=20000)
    output: str = Field(default="", max_length=20000)
    expected: str = Field(default="", max_length=20000)
    latency_ms: float | None = Field(None, ge=0, allow_inf_nan=False)
    cost_usd: float | None = Field(None, ge=0, allow_inf_nan=False)
    attempts: int = Field(1, ge=1, le=100)
    category: str = Field("", max_length=100)
    summary: str | None = Field(None, min_length=1, max_length=5000)
    messages: list[dict] = Field(default_factory=list, max_length=500)
    tool_calls: list[dict] = Field(default_factory=list, max_length=500)
    scores: dict[ShortName, bool | None] = Field(default_factory=dict, max_length=100)


def snapshot(run):
    return dict(
        id=run.id,
        kind="python",
        name=run.name,
        status=run.status,
        total=run.total,
        done=run.done,
        failed=run.failed,
        passed=run.passed,
        created_at=run.created_at,
        config=run.config,
    )


@router.post("/experiments")
async def create(plan: Plan, caller: Principal = Depends(require_user), db: AsyncSession = DB):
    if plan.dataset_version is not None:
        ds = await db.get(DatasetVersion, (caller.project_id, plan.dataset, plan.dataset_version))
        if not ds or ds.digest != plan.dataset_digest or ds.size != plan.total:
            raise HTTPException(422, "Dataset version does not match these examples.")
    run = PythonRun(
        id=str(uuid4()),
        project_id=caller.project_id,
        name=plan.name,
        total=plan.total,
        config=plan.model_dump(exclude={"name", "total"}),
    )
    db.add(run)
    await db.flush()
    result = snapshot(run)
    await db.commit()
    return result


async def find(db, project, rid, lock=False):
    query = select(PythonRun).where(PythonRun.id == rid, PythonRun.project_id == project)
    run = await db.scalar(query.with_for_update() if lock else query)
    if not run:
        raise HTTPException(404, "Experiment not found.")
    return run


@router.post("/experiments/{rid}/results")
async def append(
    rid: str, body: Result, caller: Principal = Depends(require_user), db: AsyncSession = DB
):
    run = await find(db, caller.project_id, rid, True)
    if run.status != "RUNNING" or body.position != run.done:
        raise HTTPException(409, "Expected the next position on a running experiment.")
    if not run.config["include_content"] and (
        body.input or body.output or body.expected or body.messages or body.tool_calls
    ):
        raise HTTPException(422, "Content upload is off for this run.")
    if len(canonical([body.messages, body.tool_calls])) > 100000:
        raise HTTPException(413, "Conversation and tool data exceed 100 KB.")
    if run.config.get("grading_digest") and (
        not body.scores or set(body.scores) != set(run.config["evaluators"])
    ):
        raise HTTPException(422, "Submit a score for every planned evaluator.")
    if body.scores:
        scores = body.scores.values()
        expected = "FAIL" if False in scores else "INCOMPLETE" if None in scores else "PASS"
        if expected != body.verdict:
            raise HTTPException(422, "Verdict disagrees with evaluator scores.")
    if body.summary is not None:
        if run.done + 1 != run.total:
            raise HTTPException(422, "Provide a summary with the final example.")
        run.config = {**run.config, "summary": body.summary}
    db.add(
        PythonResult(
            run_id=rid, position=body.position, result=body.model_dump(exclude={"summary"})
        )
    )
    run.done += 1
    run.failed += int(body.verdict == "FAIL")
    run.passed += int(body.verdict == "PASS")
    if run.done == run.total:
        run.status = "DONE"
    result = snapshot(run)
    await db.commit()
    return result


@router.post("/experiments/{rid}/stop")
async def stop(rid: str, caller: Principal = Depends(require_user), db: AsyncSession = DB):
    run = await find(db, caller.project_id, rid, True)
    if run.status == "RUNNING":
        run.status = "CANCELLED"
    result = snapshot(run)
    await db.commit()
    return result


async def grades(db, rid, count):
    r = PythonResult
    result = await db.execute(
        select(
            r.result["verdict"].as_string(),
            r.result["scores"],
            r.result["category"].as_string(),
            r.result["cost_usd"].as_float(),
            r.result["latency_ms"].as_float(),
            r.result["attempts"].as_integer(),
        )
        .where(r.run_id == rid, r.position < count)
        .order_by(r.position)
    )
    return [
        dict(verdict=v, scores=s, category=c, cost_usd=price, latency_ms=ms, attempts=n or 1)
        for v, s, c, price, ms, n in result
    ]


@router.get("/experiments/{rid}")
async def detail(
    rid: str,
    offset: int = 0,
    failures: bool = False,
    metrics: bool = False,
    limit: int = 100,
    project: str = Depends(get_project_id),
    db: AsyncSession = DB,
):
    run = await find(db, project, rid)
    rows = await db.scalars(
        select(PythonResult.result)
        .where(
            PythonResult.run_id == rid,
            PythonResult.result["verdict"].as_string() == "FAIL" if failures else True,
            PythonResult.position < run.done,
        )
        .order_by(PythonResult.position)
        .offset(max(offset, 0))
        .limit(max(1, min(limit, 200)))
    )
    data = {**snapshot(run), "results": list(rows)}
    if metrics:
        data["metrics"] = insights(await grades(db, rid, run.done))
    return data


@router.get("/experiments")
async def index(project: str = Depends(get_project_id), db: AsyncSession = DB):
    def recent(model, *columns):
        return (
            select(*columns)
            .where(model.project_id == project)
            .order_by(model.created_at.desc(), model.id)
            .limit(100)
        )

    rows = [snapshot(run) for run in await db.scalars(recent(PythonRun, PythonRun))]
    # Leave prompts, per-seed summaries and runtime snapshots out of this polling path.
    a = AuditRun
    audits = recent(
        a,
        a.id,
        a.audit_id,
        a.status,
        a.created_at,
        a.total,
        a.done,
        a.spend_usd,
        a.config["audit_name"].as_string(),
        a.config["remediation"]["arm"].as_string(),
        a.config["target"]["model"].as_string(),
        a.summary["verdicts"]["ELICITED"].as_integer(),
    )
    for rid, aid, status, stamp, total, done, spend, name, arm, target, failed in await db.execute(
        audits
    ):
        rows.append(
            dict(
                id=rid,
                kind="audit",
                audit_id=aid,
                status=status,
                created_at=stamp,
                total=total,
                done=done,
                spend=spend,
                name=(name or "Audit") + (" · " + arm if arm else ""),
                target=target,
                failed=failed,
            )
        )
    for run in await db.scalars(recent(GateRun, GateRun)):
        rows.append(
            dict(
                id=run.id,
                kind="gate",
                name=run.git_ref or "Scenario gate",
                status=run.status,
                created_at=run.created_at,
                total=run.total,
                done=run.total if run.finished_at else run.passed + run.failed,
                failed=run.failed,
            )
        )
    return sorted(rows, key=lambda r: r["created_at"].timestamp(), reverse=True)


class ImportFile(BaseModel):
    format: Literal["csv", "jsonl"]
    content: str = Field(max_length=10000000)
    input_key: str = "input"
    expected_key: str = "expected"


@router.post("/datasets/preview")
def preview_import(body: ImportFile, caller: Principal = Depends(require_user)):
    source = io.StringIO(body.content.lstrip("\ufeff"), newline="")
    try:
        records = (
            csv.DictReader(source, strict=True)
            if body.format == "csv"
            else (json.loads(line) for line in source if line.strip())
        )
        return dataset(
            "preview", records, input_key=body.input_key, expected_key=body.expected_key
        ).rows
    except (ValueError, TypeError, csv.Error) as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/datasets/diff")
async def compare_versions(
    name: str,
    before: int,
    after: int,
    offset: int = 0,
    caller: Principal = Depends(require_user),
    db: AsyncSession = DB,
):
    a = await db.get(D, (caller.project_id, name, before))
    b = await db.get(D, (caller.project_id, name, after))
    if not a or not b:
        raise HTTPException(404, "Dataset version not found.")
    changes = differences(a.rows, b.rows)
    start = max(0, offset)
    return {"total": len(changes), "changes": changes[start : start + 20]}


class Snapshot(BaseModel):
    base_version: int | None = Field(None, ge=0)
    name: ShortName
    rows: list[dict] = Field(min_length=1, max_length=100000)


D = DatasetVersion
metadata_columns = (D.name, D.version, D.digest, D.size, D.created_at)


@router.post("/datasets")
async def save_dataset(
    body: Snapshot, caller: Principal = Depends(require_user), db: AsyncSession = DB
):
    if not body.name.strip() or body.name.strip() != body.name:
        raise HTTPException(422, "Include a dataset name and rows with input and expected.")
    try:
        for row in body.rows:
            validate_example(row)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if len(canonical(body.rows)) > 10_000_000:
        raise HTTPException(413, "Split this snapshot into datasets under 10 MB.")
    digest = fingerprint(body.rows)
    latest = (
        await db.execute(
            select(D.version, D.digest)
            .where(D.project_id == caller.project_id, D.name == body.name)
            .order_by(D.version.desc())
            .limit(1)
        )
    ).first()
    if latest and latest.digest == digest:
        return dict(version=latest.version, digest=digest)
    if body.base_version is not None and body.base_version != (latest.version if latest else 0):
        raise HTTPException(409, "A newer version exists. Reload it or save under a new name.")
    version = latest.version + 1 if latest else 1
    db.add(
        D(
            project_id=caller.project_id,
            name=body.name,
            version=version,
            digest=digest,
            size=len(body.rows),
            rows=body.rows,
        )
    )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Another version was saved. Refresh and retry.") from None
    return dict(version=version, digest=digest)


@router.get("/datasets")
async def list_datasets(caller: Principal = Depends(require_user), db: AsyncSession = DB):
    return (
        (
            await db.execute(
                select(*metadata_columns)
                .where(D.project_id == caller.project_id)
                .order_by(D.name, D.version.desc())
            )
        )
        .mappings()
        .all()
    )


@router.get("/datasets/snapshot")
async def dataset_snapshot(
    name: str,
    version: int | None = None,
    offset: int = 0,
    limit: int = 100000,
    caller: Principal = Depends(require_user),
    db: AsyncSession = DB,
):
    row = await db.scalar(
        select(D)
        .where(
            D.project_id == caller.project_id,
            D.name == name,
            D.version == version if version is not None else True,
        )
        .order_by(D.version.desc())
        .limit(1)
    )
    if not row:
        raise HTTPException(404, "Dataset version not found.")
    start = max(0, offset)
    return dict(
        name=name,
        version=row.version,
        digest=row.digest,
        size=row.size,
        rows=row.rows[start : start + max(1, limit)],
        pending=sum(r.get("review") == "pending" for r in row.rows),
    )


@router.get("/experiments/{rid}/compare")
async def compare_runs(
    rid: str,
    baseline: str,
    offset: int = 0,
    live: bool = False,
    all_examples: bool = False,
    caller: Principal = Depends(require_user),
    db: AsyncSession = DB,
):
    a = await find(db, caller.project_id, baseline)
    b = await find(db, caller.project_id, rid)
    if not live and (a.status != "DONE" or b.status != "DONE"):
        raise HTTPException(409, "Both runs must be complete.")
    if a.total != b.total or any(
        not a.config.get(k) or a.config[k] != b.config.get(k)
        for k in ("dataset_digest", "grading_digest")
    ):
        raise HTTPException(422, "Use identical ordered examples and evaluator versions.")
    r = PythonResult

    count = min(a.done, b.done)
    left, right = await grades(db, a.id, count), await grades(db, b.id, count)
    report = paired(left, right, offset=max(0, offset), limit=50)
    report["metrics"] = matched_metrics(left, right)
    report["complete"] = a.status == b.status == "DONE"
    if not report["complete"]:
        report["p_value"] = None
        for k in ("baseline", "candidate"):
            report[k]["interval"] = None
    if all_examples:
        report["changes"] = [
            dict(position=i, change="paired", evaluators=list(left[i]["scores"]))
            for i in range(max(0, offset), min(count, max(0, offset) + 50))
        ]
    changes = report["changes"]
    if changes:
        for key, run in (("baseline", a), ("candidate", b)):
            records = await db.scalars(
                select(r.result)
                .where(r.run_id == run.id, r.position.in_([row["position"] for row in changes]))
                .order_by(r.position)
            )
            for change, record in zip(changes, records, strict=True):
                change[key] = record
    return report
