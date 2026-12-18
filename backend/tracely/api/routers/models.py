"""A workspace's own model list: OpenRouter's public catalog, searchable, and the models the
workspace added from it on top of the built-in list (`provider._CURATED_MODELS`).

An added model shows in every model picker (`provider.picker_models`) and runs through the same
OpenRouter path as a built-in one, on the workspace's own key. Removing one never rewrites what
already names it: a column or an audit on it keeps running on it.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from tracely.api.auth import get_project_id, require_user
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.llm import provider

router = APIRouter(prefix="/api")

_MODALITIES = ("", "text", "image", "audio", "video", "file")


@router.get("/models/catalog")
async def search_catalog(
    q: str = Query("", max_length=200),
    modality: str = Query("", description="keep models that take this input"),
    limit: int = Query(50, ge=1, le=200),
    project_id: str = Depends(get_project_id),  # noqa: ARG001 — scoping only: any member may search
) -> dict:
    """Search OpenRouter's public model catalog by id, name and vendor. `reachable` is false when
    the catalog has never loaded; the search is then empty, not an error, so the page can say so
    and keep the already added models usable. Cached for an hour (`provider._MODELS_TTL_S`)."""
    if modality not in _MODALITIES:
        raise HTTPException(status_code=400, detail=f"modality must be one of: {', '.join(_MODALITIES[1:])}")

    def work() -> dict:
        models, total = provider.search_catalog(q, modality, limit)
        return {
            "reachable": provider.catalog_reachable(),
            "total": total,
            "models": [
                {**m, "built_in": provider.is_built_in(m["id"]), "outputs_text": provider.outputs_text(m)}
                for m in models
            ],
        }

    return await run_in_threadpool(work)


def _project_models(s, project_id: str) -> dict:
    proj = repo.project_get(s, project_id)
    reachable = provider.catalog_reachable()
    out = []
    for mid in repo.project_models_list(s, project_id):
        entry = provider.catalog_model(mid)
        out.append({
            "id": mid,
            **({k: v for k, v in entry.items() if k != "id"} if entry else {"name": mid, "vendor": mid.split("/")[0]}),
            # Only meaningful while the catalog is loaded: an id OpenRouter stopped listing.
            "in_catalog": entry is not None if reachable else None,
        })
    return {
        "models": out,
        "key_configured": bool(proj and proj.openrouter_api_key_encrypted),
        "catalog_reachable": reachable,
    }


@router.get("/project/models")
async def list_project_models(project_id: str = Depends(get_project_id)) -> dict:
    """The models this workspace added, with their catalog details, whether it has an OpenRouter
    key to run them on, and whether the catalog is reachable right now."""

    def work() -> dict:
        with SyncSessionLocal() as s:
            return _project_models(s, project_id)

    return await run_in_threadpool(work)


class AddModelBody(BaseModel):
    model_id: str = Field(min_length=3, max_length=128)  # = projects.assistant_model


@router.post("/project/models", dependencies=[Depends(require_user)])
async def add_project_model(body: AddModelBody, project_id: str = Depends(get_project_id)) -> dict:
    """Add one OpenRouter model to the workspace's list. The id must be in OpenRouter's catalog
    and write text (every picker needs that). Allowed without an OpenRouter key: the model just
    can't run until one is set. Behind `require_user`: what a workspace's columns can spend on is
    a people decision, not a CI key's."""
    mid = body.model_id.strip()

    def work() -> dict:
        if not provider.catalog_reachable():
            raise HTTPException(
                status_code=503,
                detail="OpenRouter's model catalog is unreachable right now, so the id can't be "
                "checked. Try again in a minute.",
            )
        entry = provider.catalog_model(mid)
        if entry is None:
            raise HTTPException(status_code=400, detail=f"{mid} is not in OpenRouter's model catalog")
        if provider.is_built_in(mid):
            raise HTTPException(status_code=409, detail=f"{mid} is already built in")
        if not provider.outputs_text(entry):
            raise HTTPException(
                status_code=400,
                detail=f"{mid} outputs {', '.join(entry['output_modalities'])} only; the model "
                "pickers need a model that writes text",
            )
        with SyncSessionLocal() as s:
            if not repo.project_models_add(s, project_id, mid):
                raise HTTPException(status_code=404, detail="project not found")
            return _project_models(s, project_id)

    return await run_in_threadpool(work)


@router.delete("/project/models/{model_id:path}", dependencies=[Depends(require_user)])
async def remove_project_model(model_id: str, project_id: str = Depends(get_project_id)) -> dict:
    """Take a model off the workspace's list. Columns, audits and scenarios that already name it
    keep it; their pickers show it as no longer in the model list."""

    def work() -> dict:
        with SyncSessionLocal() as s:
            if not repo.project_models_remove(s, project_id, model_id):
                raise HTTPException(status_code=404, detail=f"{model_id} is not in this workspace's model list")
            return _project_models(s, project_id)

    return await run_in_threadpool(work)
