"""Project-level settings: destructive maintenance (wipe the workspace's data) + the workspace's
own OpenRouter key for LLM eval spend.

Pure HTTP shaping — ClickHouse deletes live in `infrastructure.clickhouse.deletes`, Postgres in
`infrastructure.db.repositories`, encryption in `infrastructure.llm.provider`.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from tracely.api.auth import get_project_id, require_operator, require_role, require_user
from tracely.api.user_actions import record_now
from tracely.auth import Principal, ingest_keys
from tracely.config import settings
from tracely.domain.evaluation.rolling_summary import budget_problem
from tracely.infrastructure.spans import async_reader, deletes
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.session import get_session
from tracely.infrastructure.llm import checkpointer, provider
from tracely.services import assistant_service, demo_seed, purge_service

log = structlog.get_logger()

router = APIRouter(prefix="/api")

CONFIRM = "DELETE"


class WipeBody(BaseModel):
    confirm: str = ""


@router.delete("/project/data", dependencies=[Depends(require_user)])
async def wipe_project_data(body: WipeBody, project_id: str = Depends(get_project_id)) -> dict:
    """Delete every trace, score and everything derived from them in this project.

    Keeps the project itself, ingest keys, users, evaluators and monitors — your configuration, so
    the workspace is immediately usable again. Send `{"confirm": "DELETE"}`; anything else is a
    400, which is the whole guard against a stray curl.

    "Everything" includes the raw OTLP bodies in object storage, which are the source of truth and
    hold the customer's payloads verbatim — deleting only the ClickHouse rows would empty the UI
    while leaving every byte on disk, and nothing left in the product could ever reach them again.
    Audit transcripts, recordings and snapshots go with the runs. Chat attachments and the files
    attached to audit seeds stay: they are not traces (a workspace delete takes those).

    Inline: mask the ClickHouse rows, then Postgres — the fast part, so the UI is empty on the next
    fetch. Queued (`purge_service.schedule_purge`): the blobs and the rewrite that takes the masked
    rows off disk. Those used to run here and took longer than any request lives — MinIO needed
    197 s just to list one workspace's bodies — so a deploy killed the wipe half-way and the bucket
    kept 2 GB. Only bodies written before this request go: anything ingested while the purge is
    queued is new data. Idempotent — run it again if the Postgres half fails.
    """
    if body.confirm != CONFIRM:
        raise HTTPException(status_code=400, detail=f"confirm must be exactly '{CONFIRM}'")

    pressed_at = datetime.now(timezone.utc)
    events = await deletes.delete_project_events(project_id)
    await record_now()  # the traces are gone, whatever happens below

    def work():
        with SyncSessionLocal() as s:
            return repo.project_data_delete(s, project_id)

    registry = await run_in_threadpool(work)
    # The judge's own conversations: LangGraph's tables, so not reachable from the registry
    # session above. They quote the customer's messages verbatim, and `project_data_delete` has
    # just removed the chain-progress rows they pair with — leaving them would keep a copy of the
    # very data this endpoint promises to delete.
    chats = await run_in_threadpool(checkpointer.delete_project_chats, project_id)
    # The raw OTLP bodies + the masked rows' disk. Without this the UI empties while every byte
    # the customer sent stays in the bucket — see the docstring for why it is not inline.
    await run_in_threadpool(purge_service.schedule_purge, project_id, pressed_at)
    return {
        "deleted": {
            **events,
            **registry,
            **({"judge_chats": chats} if chats else {}),
        },
        "purge": "queued",
    }


@router.post("/project/agents/prune", dependencies=[Depends(require_user)])
async def prune_unused_agents(project_id: str = Depends(get_project_id)) -> dict:
    """Delete registered agents that have no spans and nothing referencing them.

    Agents are derived from what traces DECLARE (`tracely.agent.id`), so this clears out the ones
    an earlier attribution rule invented from framework attributes — every sub-agent an OpenAI
    Agents / CrewAI / ADK harness spins up used to land in the registry. Safe and idempotent: an
    agent still referenced by a scenario, case, gate or endpoint is kept.
    """
    live = await async_reader.agent_ids_with_spans(project_id)

    def work() -> list[str]:
        with SyncSessionLocal() as s:
            return repo.agents_prune(s, project_id, live)

    pruned = await run_in_threadpool(work)
    log.info("agents_pruned", project_id=project_id, count=len(pruned))
    return {"pruned": pruned, "kept": len(live)}


@router.delete("/project")
async def delete_workspace(
    body: WipeBody, principal: Principal = Depends(require_role("OWNER", "ADMIN"))
) -> dict:
    """Delete this workspace and everything in it — traces, blobs, config, the workspace itself.

    Owners and admins only, and only the workspace you're currently in (there is no id parameter,
    so no way to aim this at someone else's). Confirm by sending the workspace's exact name.

    Refuses to delete an organization's LAST workspace: access is derived from the org, so an org
    with no workspaces locks every one of its members out of the product with a 403 and no way
    back through the UI. The surviving sibling also inherits this workspace's usage counters, so
    deleting a workspace can't be used to reset the month's quota.
    """
    project_id = principal.project_id

    def load():
        with SyncSessionLocal() as s:
            project = repo.project_get(s, project_id)
            return (project.name if project else None), repo.project_siblings(s, project_id)

    name, siblings = await run_in_threadpool(load)
    if name is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    if not siblings:
        raise HTTPException(
            status_code=409,
            detail=(
                "this is your organization's only workspace — everyone reaches Tracely through "
                "it. Create another workspace first, or delete the organization itself."
            ),
        )
    if body.confirm != name:
        raise HTTPException(
            status_code=400, detail=f"confirm must be exactly the workspace name ('{name}')"
        )

    await deletes.delete_project_events(project_id)
    await record_now(target=name)  # the traces are gone, whatever happens below

    def work():
        with SyncSessionLocal() as s:
            return repo.project_delete(s, project_id, usage_heir_id=siblings[0])

    deleted = await run_in_threadpool(work)
    # Every blob (attachments too) + the masked rows' disk, in the background — inline, a large
    # workspace's purge outlives the request. The nightly orphan sweep backstops it.
    await run_in_threadpool(purge_service.schedule_purge, project_id, None)
    # A deleted workspace never grades again, so nothing would ever reset these conversations —
    # without this they would sit until the 90-day retention sweep reached them.
    if chats := await run_in_threadpool(checkpointer.delete_project_chats, project_id):
        deleted["judge_chats"] = chats
    log.info("workspace_deleted", project_id=project_id, by=principal.user_id)
    # The caller's active-workspace cookie now points at a dead id; tell it where to go instead.
    return {"deleted": deleted, "switch_to": siblings[0]}


@router.get("/admin/milestones/funnel", dependencies=[Depends(require_operator)])
async def milestones_funnel() -> dict:
    """Deployment-wide activation funnel: real vs sample counts per milestone and the drop-off
    between consecutive milestones. The founder's inspection view — counts across every tenant,
    so operators only (`OPERATOR_USER_IDS`), never any signed-in user."""
    from tracely.services import milestones

    def work():
        with SyncSessionLocal() as s:
            return milestones.funnel(s)

    return await run_in_threadpool(work)


@router.post("/project/seed", dependencies=[Depends(require_user)])
async def seed_project_demo(
    project_id: str = Depends(get_project_id), session: AsyncSession = Depends(get_session)
) -> dict:
    """Populate this workspace with the demo dataset — traces, clusters, cases, gates, scenarios.

    Available in every environment, prod included: it's how a workspace stops being a set of empty
    pages. Queued, not inline — the seeder drives the product through its own HTTP API and takes
    minutes. Idempotent, so a double-click just costs time.
    """

    if not demo_seed.available():  # trimmed image that ships without scripts/
        raise HTTPException(status_code=501, detail="seed_demo.py is not present in this image")
    def seed_audits():
        from tracely.services.audit_demo import seed

        with SyncSessionLocal() as s:
            count = seed(s, project_id)
            s.commit()
            return count

    added = await run_in_threadpool(seed_audits)
    # Stored keys can't be read back. The seeder runs for minutes; an hour is ample.
    _, ingest_key = await ingest_keys.mint_internal(
        session, project_id, "Demo data", timedelta(hours=1)
    )
    if not demo_seed.launch(ingest_key):
        raise HTTPException(503, "Audit templates are ready, but the trace seeder could not start. Try again.")
    return {"queued": True, "audits_added": added}


# ── workspace OpenRouter key ──────────────────────────────────────────────────


class OpenRouterKeyIn(BaseModel):
    api_key: str = Field(min_length=1, max_length=200)


class OpenRouterKeyOut(BaseModel):
    configured: bool


class UiPrefsBody(BaseModel):
    # free-form but tiny: today only `hiddenTypes: list[str]`. Size-capped so this can never
    # become an unbounded dumping ground.
    prefs: dict

    @classmethod
    def validate_size(cls, prefs: dict) -> dict:
        if len(json.dumps(prefs)) > 4096:
            raise HTTPException(status_code=400, detail="prefs too large")
        return prefs


@router.get("/project/ui-prefs")
async def get_ui_prefs(project_id: str = Depends(get_project_id)) -> dict:
    """Workspace UI defaults (e.g. `hiddenTypes`). A browser's explicit local filter wins over
    these; absent one, every member's views start from here."""

    def work() -> dict:
        with SyncSessionLocal() as s:
            return repo.project_ui_prefs_get(s, project_id)

    return {"prefs": await run_in_threadpool(work)}


@router.put("/project/ui-prefs")
async def set_ui_prefs(body: UiPrefsBody, project_id: str = Depends(get_project_id)) -> dict:
    """Replace the workspace UI defaults. Deliberately NOT behind `require_user`: these are
    cosmetic view defaults — no data, no secrets, nothing destroyed — and dev mode has no
    human principal to satisfy."""
    prefs = UiPrefsBody.validate_size(body.prefs)

    def work() -> dict:
        with SyncSessionLocal() as s:
            return repo.project_ui_prefs_set(s, project_id, prefs)

    return {"prefs": await run_in_threadpool(work)}


class RollingSummaryConfigBody(BaseModel):
    max_tokens: int | None = None
    step_max_tokens: int | None = None


def _rolling_summary_config(s, project_id: str) -> dict:
    from tracely.services.rolling_summary_service import RollingSummaryService

    return {
        "config": RollingSummaryService.budget_for(s, project_id).to_json(),
        "defaults": {
            "max_tokens": settings.rolling_summary_max_tokens,
            "step_max_tokens": settings.rolling_summary_step_max_tokens,
        },
        "custom": bool(repo.project_rolling_summary_config_get(s, project_id)),
    }


@router.get("/project/rolling-summary-config")
async def get_rolling_summary_config(project_id: str = Depends(get_project_id)) -> dict:
    """The workspace's rolling-summary budget (what backs `@HISTORY` / `@ROLLING_SUMMARY`), the
    server defaults it falls back to, and whether it has been customized."""

    def work() -> dict:
        with SyncSessionLocal() as s:
            return _rolling_summary_config(s, project_id)

    return await run_in_threadpool(work)


@router.put("/project/rolling-summary-config", dependencies=[Depends(require_user)])
async def set_rolling_summary_config(
    body: RollingSummaryConfigBody, project_id: str = Depends(get_project_id)
) -> dict:
    """Set the budget (omit a field to use its default; both omitted = back to defaults). Behind
    `require_user`: it changes what every history-reading judge sees and how often the summarizer
    spends on the workspace's key — a people decision, not a CI key's. Applies to summaries built
    from now on; existing threads keep theirs until regenerated."""
    raw = body.model_dump(exclude_none=True)
    problem = budget_problem(raw)
    if problem:
        raise HTTPException(status_code=400, detail=problem)

    def work() -> dict:
        with SyncSessionLocal() as s:
            repo.project_rolling_summary_config_set(s, project_id, raw)
            return _rolling_summary_config(s, project_id)

    return await run_in_threadpool(work)


class AssistantModelBody(BaseModel):
    model: str | None = None  # None / "" = back to the server default


def _assistant_model(s, project_id: str) -> dict:
    own = repo.project_assistant_model_get(s, project_id)
    # The choices the assistant can actually run on: listed under its own key scope, not the
    # evaluators' (`use_project_key`), which narrows to openai/* in a workspace with no key.
    added = repo.project_models_list(s, project_id)
    with provider.use_assistant_key(project_id):
        models = [m for m in provider.picker_models(added) if m["kind"] == "llm"]
    ids = {m["id"] for m in models}
    for mid in {settings.assistant_model, own} - ids - {None}:
        # Saved, still what the assistant runs on — never swapped for a listed model.
        models.insert(
            0, {"id": mid, "label": f"{mid} (not in the model list)", "kind": "llm", "context_tokens": None}
        )
    return {
        "model": own or settings.assistant_model,
        "default": settings.assistant_model,
        "custom": bool(own),
        "models": models,
    }


@router.get("/project/assistant-model")
async def get_assistant_model(project_id: str = Depends(get_project_id)) -> dict:
    """The model the in-app assistant answers on in this workspace, the server default it falls
    back to, whether it has been customized, and the models it can be set to."""

    def work() -> dict:
        with SyncSessionLocal() as s:
            return _assistant_model(s, project_id)

    return await run_in_threadpool(work)


@router.put("/project/assistant-model", dependencies=[Depends(require_user)])
async def set_assistant_model(
    body: AssistantModelBody, project_id: str = Depends(get_project_id)
) -> dict:
    """Pick the assistant's model (null = back to the server default). Behind `require_user`: on a
    deployment with a server key this spends OUR credit at the chosen model's price — a people
    decision, not a CI key's. The per-conversation budget still caps it."""
    model = (body.model or "").strip() or None
    if model and ("/" not in model or len(model) > 128):
        raise HTTPException(
            status_code=400, detail="model must be an OpenRouter id like anthropic/claude-sonnet-5.5"
        )
    if model and provider.is_decision_model(model):
        raise HTTPException(
            status_code=400, detail=f"{model} is a classifier, it can't hold a conversation"
        )

    def refusal() -> str:
        with provider.use_assistant_key(project_id) as on_our_credit:
            return assistant_service.unpriced_on_our_credit(model) if on_our_credit else ""

    problem = await run_in_threadpool(refusal) if model else ""
    if problem:
        raise HTTPException(status_code=400, detail=problem)

    def work() -> dict | None:
        with SyncSessionLocal() as s:
            if not repo.project_assistant_model_set(s, project_id, model):
                return None
            return _assistant_model(s, project_id)

    out = await run_in_threadpool(work)
    if out is None:
        raise HTTPException(status_code=404, detail="project not found")
    return out


@router.get("/project/llm-key", response_model=OpenRouterKeyOut)
async def get_llm_key(project_id: str = Depends(get_project_id)) -> OpenRouterKeyOut:
    def work() -> bool:
        with SyncSessionLocal() as s:
            proj = repo.project_get(s, project_id)
            return bool(proj and proj.openrouter_api_key_encrypted)

    return OpenRouterKeyOut(configured=await run_in_threadpool(work))


@router.post("/project/llm-key/test", dependencies=[Depends(require_user)])
def check_llm_key(project_id: str = Depends(get_project_id)) -> dict[str, str]:
    """Check the current workspace credential without changing it or using a server key."""
    with SyncSessionLocal() as s:
        project = repo.project_get(s, project_id)
        token = project and project.openrouter_api_key_encrypted
    if not token:
        return {"status": "missing"}
    key = provider.decrypt_secret(token)
    if not key:
        return {"status": "unreadable"}
    code = provider.openrouter_key_status(key)
    return {"status": {200: "valid", 401: "invalid", 429: "limited"}.get(code, "unavailable")}


@router.put("/project/llm-key", response_model=OpenRouterKeyOut, dependencies=[Depends(require_user)])
async def set_llm_key(
    body: OpenRouterKeyIn, project_id: str = Depends(get_project_id)
) -> OpenRouterKeyOut:
    """Set this workspace's own OpenRouter key. It is REQUIRED for every LLM-backed feature
    (judge evaluators, clustering/failure intelligence, meta-analysis, rolling summary, scenario
    gates) — without one those degrade to no-op. The key itself is never returned again; only
    whether one is configured."""
    key = body.api_key.strip()
    if not key:
        raise HTTPException(status_code=400, detail="api_key is required")
    if await run_in_threadpool(provider.openrouter_key_rejected, key):
        raise HTTPException(status_code=400, detail="OpenRouter rejected this key — check that it is active.")
    try:
        encrypted = provider.encrypt_project_key(key)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from None

    def work() -> bool:
        with SyncSessionLocal() as s:
            return repo.project_set_openrouter_key(s, project_id, encrypted)

    if not await run_in_threadpool(work):
        raise HTTPException(status_code=404, detail="project not found")
    provider.invalidate_project_key(project_id)
    return OpenRouterKeyOut(configured=True)


@router.delete("/project/llm-key", response_model=OpenRouterKeyOut, dependencies=[Depends(require_user)])
async def clear_llm_key(project_id: str = Depends(get_project_id)) -> OpenRouterKeyOut:
    """Clear the workspace key — every LLM-backed feature stops running for this project."""

    def work() -> bool:
        with SyncSessionLocal() as s:
            return repo.project_set_openrouter_key(s, project_id, None)

    await run_in_threadpool(work)
    provider.invalidate_project_key(project_id)
    return OpenRouterKeyOut(configured=False)


class ReplayRetention(BaseModel):
    days: Literal[7, 30, 90] | None


@router.get("/project/replay-storage", dependencies=[Depends(require_user)])
def replay_storage(project_id: str = Depends(get_project_id)):
    from tracely.services.replay_storage import inventory

    return inventory(project_id)


@router.put("/project/replay-storage")
def set_replay_retention(body: ReplayRetention, principal: Principal = Depends(require_role("OWNER", "ADMIN"))):
    with SyncSessionLocal() as db:
        project = repo.project_get(db, principal.project_id)
        if not project:
            raise HTTPException(404, "Workspace not found")
        project.replay_retention_days = body.days
        db.commit()
    return {"retention_days": body.days}
