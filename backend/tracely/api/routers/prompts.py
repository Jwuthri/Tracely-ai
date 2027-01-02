"""Versioned prompts, and the playground that tests them.

An ingest key reads prompts: applications fetch them at run time. Saving a version, moving a label
and running the playground change what production runs or spend money, so they need a person.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool
from tracely_sdk.comparison import fingerprint
from tracely_sdk.prompts import variables

from tracely.api.auth import get_project_id, require_user
from tracely.api.user_actions import note
from tracely.auth import Principal
from tracely.domain import prompts
from tracely.infrastructure.db import experiment_queries, prompt_queries
from tracely.infrastructure.db.models import PlaygroundRun, PromptLabel, PromptVersion, User
from tracely.infrastructure.db.session import get_session
from tracely.services import prompt_playground

router = APIRouter(prefix="/api")
DB = Depends(get_session)
LATEST = "latest"  # always the newest version, so nobody can store it as a label
Name = Path(pattern=prompts.NAME)
Label = Path(pattern=prompts.LABEL)


async def _author(db: AsyncSession, caller: Principal) -> str:
    user = await db.get(User, caller.user_id) if caller.user_id else None
    return (user.email if user else None) or caller.user_id or "local development"


def _snapshot(row: PromptVersion, labels: list[str]) -> dict:
    return {
        "name": row.name, "version": row.version, **row.content, "note": row.note, "author": row.author,
        "created_at": row.created_at, "labels": labels, "variables": variables(row.content["messages"]),
    }


async def _labels(db: AsyncSession, project: str, name: str | None = None) -> dict[tuple[str, int], list[str]]:
    found: dict[tuple[str, int], list[str]] = {}
    for row in await prompt_queries.labels_list(db, project, name):
        found.setdefault((row.name, row.version), []).append(row.label)
    return found


async def _find(db: AsyncSession, project: str, name: str, **which) -> PromptVersion:
    row = await prompt_queries.version_get(db, project, name, **which)
    if not row:
        wanted = f"label {which['label']!r}" if which.get("label") else f"version {which.get('version')}"
        raise HTTPException(404, f"Prompt {name!r} has no {wanted} in this workspace.")
    return row


@router.get("/prompts")
async def list_prompts(project: str = Depends(get_project_id), db: AsyncSession = DB) -> list[dict]:
    """Every prompt: its newest version number, and where each label points."""
    labels: dict[str, dict[str, int]] = {}
    for row in await prompt_queries.labels_list(db, project):
        labels.setdefault(row.name, {})[row.label] = row.version
    return [
        {"name": r.name, "version": r.version, "updated_at": r.updated_at, "labels": labels.get(r.name, {})}
        for r in await prompt_queries.prompts_list(db, project)
    ]


class NewVersion(prompts.Content):
    name: str = Field(pattern=prompts.NAME)
    note: str = Field("", max_length=500)
    base_version: int | None = Field(None, ge=0)


@router.post("/prompts")
async def save_version(
    body: NewVersion, caller: Principal = Depends(require_user), db: AsyncSession = DB
) -> dict:
    """Save a new version. Content identical to the newest version returns that version
    (`created: false`). `base_version` refuses the save when someone else saved in between;
    0 means the name must be new."""
    content = body.body()
    digest = fingerprint(content)
    latest = await prompt_queries.version_get(db, caller.project_id, body.name)
    newest = latest.version if latest else 0
    if body.base_version is not None and body.base_version != newest:
        raise HTTPException(409, f"{body.name!r} is now at version {newest}. Reload it, or save under a new name.")
    if latest and latest.digest == digest:
        note(body.name, version=newest)
        return {"name": body.name, "version": newest, "created": False}
    db.add(PromptVersion(
        project_id=caller.project_id, name=body.name, version=newest + 1, content=content, digest=digest,
        note=body.note.strip(), author=await _author(db, caller),
    ))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Another version was saved at the same time. Reload and retry.") from None
    note(body.name, version=newest + 1)
    return {"name": body.name, "version": newest + 1, "created": True}


@router.get("/prompts/{name}")
async def get_prompt(
    name: str = Name,
    label: str | None = Query(None, max_length=40),
    version: int | None = Query(None, ge=1),
    project: str = Depends(get_project_id),
    db: AsyncSession = DB,
) -> dict:
    """One version, by label (`production` when nothing is asked for; `latest` is the newest) or
    by number. What `tracely_sdk.get_prompt` calls."""
    if label and version is not None:
        raise HTTPException(422, "Ask for a label or a version, not both.")
    if version is None:
        label = label or "production"
    row = await _find(db, project, name, version=version, label=None if label == LATEST else label)
    return _snapshot(row, (await _labels(db, project, name)).get((name, row.version), []))


@router.get("/prompts/{name}/versions")
async def list_versions(
    name: str = Name, project: str = Depends(get_project_id), db: AsyncSession = DB
) -> list[dict]:
    """Newest first, without the messages."""
    labels = await _labels(db, project, name)
    rows = [
        {**r, "labels": labels.get((name, r["version"]), [])}
        for r in (await prompt_queries.versions_list(db, project, name)).mappings()
    ]
    if not rows:
        raise HTTPException(404, f"Prompt {name!r} does not exist in this workspace.")
    return rows


@router.get("/prompts/{name}/diff")
async def diff_versions(
    before: int, after: int, name: str = Name, project: str = Depends(get_project_id), db: AsyncSession = DB
) -> dict:
    """Line by line: `{kind: same | added | removed, text}`."""
    a = await _find(db, project, name, version=before)
    b = await _find(db, project, name, version=after)
    return {"before": before, "after": after, "lines": prompts.diff(a.content, b.content)}


class Move(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)


@router.put("/prompts/{name}/labels/{label}")
async def move_label(
    body: Move, name: str = Name, label: str = Label,
    caller: Principal = Depends(require_user), db: AsyncSession = DB,
) -> dict:
    """Point a label at a version. Applications that fetch by this label get it at their next
    refresh."""
    if label == LATEST:
        raise HTTPException(422, "'latest' always means the newest version and can't be moved.")
    await _find(db, caller.project_id, name, version=body.version)
    await db.merge(PromptLabel(
        project_id=caller.project_id, name=name, label=label, version=body.version,
        moved_by=await _author(db, caller), moved_at=datetime.now(UTC),
    ))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "The label was moved at the same time. Reload and retry.") from None
    return {"name": name, "label": label, "version": body.version}


@router.delete("/prompts/{name}/labels/{label}")
async def remove_label(
    name: str = Name, label: str = Label, caller: Principal = Depends(require_user), db: AsyncSession = DB
) -> dict:
    """Remove a label. Applications that fetch by it then get a 404."""
    if not await prompt_queries.label_delete(db, caller.project_id, name, label):
        raise HTTPException(404, f"Prompt {name!r} has no label {label!r}.")
    await db.commit()
    return {"name": name, "label": label, "removed": True}


# ── playground ───────────────────────────────────────────────────────────────


async def _grid(db: AsyncSession, project: str, grid: prompts.Grid) -> dict:
    """The stored form of a grid: variants whose saved version is verified, rows, dataset."""
    variants = []
    for v in grid.variants:
        body = v.body()
        saved = (
            await prompt_queries.version_get(db, project, v.prompt_name, version=v.prompt_version)
            if v.prompt_name and v.prompt_version else None
        )
        # Another model or temperature is what a comparison varies. Other words are a draft.
        same = bool(saved) and all(saved.content[k] == body[k] for k in ("messages", "tools"))
        body |= {"prompt_name": v.prompt_name if same else None, "prompt_version": v.prompt_version if same else None}
        variants.append(body)
    if grid.dataset is None:
        return {"variants": variants, "rows": [{"input": r} for r in grid.rows or []], "dataset": None, "check": "none"}
    found = await experiment_queries.dataset_get(db, project, grid.dataset.name, grid.dataset.version)
    if not found:
        raise HTTPException(404, "Dataset version not found.")
    # As `Dataset.ready()` in the SDK: rows waiting for review or rejected are not examples yet.
    ready = [r for r in found.rows if r.get("review") not in ("pending", "rejected")]
    if not ready:
        raise HTTPException(422, "This dataset has no approved examples.")
    return {
        "variants": variants,
        "rows": ready[: grid.dataset.limit],
        "dataset": {"name": found.name, "version": found.version},
        "check": grid.check,
    }


async def _estimate(project: str, config: dict, budget: float) -> dict:
    # Prices may come from OpenRouter's catalog, over HTTP.
    try:
        return await run_in_threadpool(
            prompt_playground.estimate, project, config["variants"], config["rows"], budget
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/prompt-playground/estimate")
async def estimate_grid(
    grid: prompts.Grid, caller: Principal = Depends(require_user), db: AsyncSession = DB
) -> dict:
    """The number of calls, the most they can cost, and `problem`: why it can't run, or ""."""
    config = await _grid(db, caller.project_id, grid)
    return await _estimate(caller.project_id, config, grid.budget_usd)


def _enqueue(run_id: str) -> None:
    from tracely.workers.tasks import playground_tick

    playground_tick.apply_async((run_id,))


@router.post("/prompt-playground/runs")
async def start_run(
    grid: prompts.Grid, caller: Principal = Depends(require_user), db: AsyncSession = DB
) -> dict:
    """Start a grid on the workspace's own key. Refused for the reasons the estimate gives."""
    config = await _grid(db, caller.project_id, grid)
    quote = await _estimate(caller.project_id, config, grid.budget_usd)
    if quote["problem"]:
        raise HTTPException(422, quote["problem"])
    run = PlaygroundRun(
        id=str(uuid4()), project_id=caller.project_id, config=config, total=quote["cells"],
        budget_usd=grid.budget_usd, touched_at=time.time(),
    )
    db.add(run)
    await db.commit()
    await run_in_threadpool(_enqueue, run.id)
    return {"id": run.id, **quote}


async def _run(db: AsyncSession, project: str, run_id: str, *, lock: bool = False) -> PlaygroundRun:
    run = await prompt_queries.playground_get(db, project, run_id, lock=lock)
    if not run:
        raise HTTPException(404, "Playground run not found.")
    return run


@router.get("/prompt-playground/runs/{run_id}")
async def read_run(run_id: str, project: str = Depends(get_project_id), db: AsyncSession = DB) -> dict:
    """A grid and its finished cells. Reading a run whose worker died restarts it."""
    run = await _run(db, project, run_id)
    out = {
        "id": run.id, "status": run.status, "error": run.error, "total": run.total,
        "budget_usd": run.budget_usd, "spend_usd": run.spend_usd, "created_at": run.created_at,
        "experiments": run.experiments, **run.config,
    }
    out["cells"] = [{"position": p, **r} for p, r in await prompt_queries.playground_cells(db, run_id)]
    if run.status == "RUNNING" and await prompt_queries.playground_nudge(
        db, run_id, now=time.time(), stale_s=prompt_playground.STALE_S
    ):
        await db.commit()
        await run_in_threadpool(_enqueue, run_id)
    return out


@router.post("/prompt-playground/runs/{run_id}/cancel")
async def cancel_run(run_id: str, caller: Principal = Depends(require_user), db: AsyncSession = DB) -> dict:
    """Stop after the calls already sent, at most four."""
    run = await _run(db, caller.project_id, run_id, lock=True)
    if run.status == "RUNNING":
        run.status = "CANCELLED"
        await db.commit()
    return {"id": run_id, "status": run.status}


class Save(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=200)


@router.post("/prompt-playground/runs/{run_id}/experiments")
async def save_experiments(
    run_id: str, body: Save, caller: Principal = Depends(require_user), db: AsyncSession = DB
) -> dict:
    """Save a finished dataset run as one experiment per column. Saving twice returns the same
    experiments."""
    run = await _run(db, caller.project_id, run_id, lock=True)
    if run.experiments:
        return {"experiments": run.experiments}
    if not run.config["dataset"]:
        raise HTTPException(422, "Only a run on a dataset can be saved as an experiment.")
    if run.status != "DONE":
        raise HTTPException(409, "Only a run that completed every call can be saved as an experiment.")
    cells = {p: r for p, r in await prompt_queries.playground_cells(db, run_id)}
    rows = prompt_playground.experiments(run, cells, body.name)
    ids = [r.id for r in rows if hasattr(r, "total")]
    # Parents first: the models declare no relationship for the unit of work to order them by.
    db.add_all([r for r in rows if hasattr(r, "total")])
    await db.flush()
    db.add_all([r for r in rows if not hasattr(r, "total")])
    run.experiments = ids
    await db.commit()
    return {"experiments": ids}
