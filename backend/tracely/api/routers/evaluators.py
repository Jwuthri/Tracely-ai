"""Evaluator (= evaluation column) management: CRUD + the template library + AI generation.

An evaluator row IS a column in the trace table: `score_name` is the stable key results are
stored under, `level` picks the row granularity (CONVERSATION / AGENT_RUN / SPAN…), and
`config` carries the kind-specific knobs (judge prompt, threshold, output_type, model;
structural check + params; a code evaluator's Python). Code is only ever stored here: it runs in a
sandbox the worker starts (`services/code_eval_service.py`), only a signed-in user may write it,
and an enabled one is refused (409) on a deployment without a sandbox. Deleting an evaluator keeps its historical scores (they're keyed
by name in ClickHouse) — the column simply disappears from the grid.

Pure HTTP shaping — all Postgres access lives in `infrastructure.db.repositories`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from tracely.api.auth import USER_ROLES, get_principal, get_project_id, require_user
from tracely.api.user_actions import note
from tracely.api.trend_window import bounds
from tracely.auth import Principal
from tracely.domain.evaluation import conditions, decision
from tracely.domain.evaluation.evaluators import TEMPLATES
from tracely.domain.evaluation.evaluators import code as code_checks
from tracely.domain.evaluation.evaluators.llm_judge import OUTPUT_TYPES
from tracely.domain.evaluation.generation import generate_evaluator_config
from tracely.domain.evaluation.output_schema import model_from_json_schema
from tracely.domain.simulation import SCENARIO_SCORE_PREFIX
from tracely.domain.evaluation.template_resolver import (
    build_context,
    extract_template_variables,
    template_resolver,
    variables_for_level_json,
)
from tracely.infrastructure.spans import async_reader
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import Evaluator
from tracely.infrastructure.llm import provider
from tracely.infrastructure.llm.provider import (
    default_model_id,
    estimate_cost_usd,
    llm_enabled,
)

from tracely.services import code_eval_service

router = APIRouter(prefix="/api")

VALID_LEVELS = {"CONVERSATION", "AGENT_RUN", "SPAN", "TOOL", "GENERATION", "CHAIN"}
VALID_KINDS = {"structural", "llm_judge", "code"}
# Structural checks have a real target shape, rather than a generic prompt that can adapt to a
# level. Letting users pair them arbitrarily created scores whose stated level disagreed with
# their address (for example a TOOL score with no observation_id), so the table had nowhere to
# render the result.
STRUCTURAL_LEVELS = {
    "run_outcome": "AGENT_RUN",
    "tool_success": "TOOL",
    "tool_consistency": "AGENT_RUN",
    "latency": "AGENT_RUN",
    "required_tools": "AGENT_RUN",
}


def _validate_evaluator(kind: str, level: str, config: dict[str, Any]) -> None:
    if kind == "structural":
        check = str(config.get("check") or "")
        required_level = STRUCTURAL_LEVELS.get(check)
        if required_level is None:
            raise HTTPException(
                status_code=400,
                detail=f"unknown structural check {check!r}; choose one of {sorted(STRUCTURAL_LEVELS)}",
            )
        if level != required_level:
            raise HTTPException(
                status_code=400,
                detail=f"structural check {check!r} must use level {required_level}",
            )
        return
    if kind == code_checks.KIND:
        try:
            code_checks.check_config(level, config)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return

    output_type = str(config.get("output_type") or "score").lower()
    if output_type not in OUTPUT_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"output_type must be one of {list(OUTPUT_TYPES)}",
        )
    execution_mode = str(config.get("execution_mode") or "batch").lower()
    if execution_mode not in {"batch", "sequential"}:
        raise HTTPException(status_code=400, detail="execution_mode must be 'batch' or 'sequential'")
    # Knobs the runner would otherwise trip over mid-grade (a bad value there doesn't crash the
    # pipeline — the per-evaluator catch eats it — but the column silently stops producing scores,
    # which is the worst way to learn your threshold was the string "0.6 or so").
    if config.get("threshold") is not None and not isinstance(config["threshold"], (int, float)):
        raise HTTPException(status_code=400, detail="threshold must be a number")
    if config.get("max_spans") is not None and (
        not isinstance(config["max_spans"], int) or config["max_spans"] < 1
    ):
        raise HTTPException(status_code=400, detail="max_spans must be a positive integer")
    span_types = config.get("span_types")
    if span_types is not None:
        allowed = {"SPAN", "TOOL", "GENERATION", "CHAIN"}
        if not isinstance(span_types, list) or not set(map(str, span_types)) <= allowed:
            raise HTTPException(
                status_code=400, detail=f"span_types must be a list drawn from {sorted(allowed)}"
            )
    depends_on = config.get("depends_on")
    if depends_on is not None and (
        not isinstance(depends_on, list) or not all(isinstance(d, str) for d in depends_on)
    ):
        raise HTTPException(status_code=400, detail="depends_on must be a list of score names")
    _validate_models(output_type, config)
    problem = conditions.validate(config.get("run_if"))
    if problem:
        raise HTTPException(status_code=400, detail=problem)
    if output_type == "json" and config.get("output_schema") is not None:
        try:
            compiled = model_from_json_schema(config["output_schema"])
        except Exception:
            compiled = None
        # None also covers a schema the compiler understands but can't build a contract from —
        # the run path would silently fall back to free-form JSON, so reject it here instead.
        if compiled is None:
            raise HTTPException(
                status_code=400,
                detail="output_schema is not a usable JSON Schema (object with typed properties)",
            )


def _require_code_author(principal: Principal) -> None:
    """Writing code that runs on this deployment takes a person. An ingest key has no role, and a
    notebook's delegated key carries its owner's, so it is refused by kind. MCP and assistant tools
    re-enter these routes with the caller's own credentials, so this covers them too."""
    if principal.role not in USER_ROLES or principal.kind == "experiment":
        raise HTTPException(
            status_code=403,
            detail="creating or changing a code evaluator needs a signed-in user, not an API key",
        )


def _require_sandbox() -> None:
    if not code_eval_service.available():
        raise HTTPException(status_code=409, detail=code_eval_service.UNAVAILABLE)


def _validate_models(output_type: str, config: dict[str, Any]) -> None:
    """A decision model (a classifier — TypeSafe Jev) answers typed questions, not rubrics, so it
    and the `decision_*` output types come as a pair; and a context fallback has to be a model
    that can read MORE than the primary, which only a text model on the chat path can."""
    model = str(config.get("model") or "").strip()
    wants_decision = decision.is_decision_output(output_type)
    if model and provider.is_decision_model(model) and not wants_decision:
        raise HTTPException(
            status_code=400,
            detail=(
                f"{model} is a decision model: it answers one typed question instead of grading a "
                f"rubric, so output_type must be one of {list(decision.DECISION_OUTPUT_TYPES)}"
            ),
        )
    if wants_decision:
        if model and not provider.is_decision_model(model):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"output_type {output_type} needs a decision model (e.g. typesafe/jev-1.14); "
                    f"{model} is an LLM — use score/number/boolean/text/json with it"
                ),
            )
        # no model = the column default (`settings.column_default_model`, a decision model)
        problem = decision.validate(config)
        if problem:
            raise HTTPException(status_code=400, detail=problem)
    fallback = config.get("fallback_model")
    if fallback is not None:
        if not isinstance(fallback, str) or not fallback.strip():
            raise HTTPException(status_code=400, detail="fallback_model must be a model id, or omitted")
        if provider.is_decision_model(fallback):
            raise HTTPException(
                status_code=400,
                detail="fallback_model must be an LLM (it grades items too long for the column's model); decision models have small fixed contexts",
            )
        if fallback.strip() == model:
            raise HTTPException(status_code=400, detail="fallback_model must differ from the column's model")


def _with_condition_deps(config: dict[str, Any]) -> dict[str, Any]:
    """Every column a `run_if` reads joins `depends_on` — that is what runs it first and hands its
    result over, so a condition on a column outside it could never be true."""
    needed = conditions.columns(config.get("run_if"))
    if not needed:
        return config
    deps = list(config.get("depends_on") or [])
    return {**config, "depends_on": deps + [n for n in needed if n not in deps]}


def _pass_of(level: str, config: dict[str, Any]) -> str:
    """Which evaluation pass a column runs in. Columns only see each other's results inside one
    pass (`evaluation_service._dispatch_specs`): conversation columns run in the thread pass,
    sequential message/step columns in the ordered turn pass, batch ones on ingest, and code
    columns later still, in a sandbox batch of their own."""
    if "code" in config:  # a code evaluator's config, and no other kind's, carries `code`
        return "code"
    if level == "CONVERSATION":
        return "conversation"
    return "sequential" if str(config.get("execution_mode") or "batch") == "sequential" else "batch"


def _check_dependencies(
    s, project_id: str, kind: str, level: str, config: dict[str, Any], own_score_name: str = ""
) -> None:
    """Reject a Depends On / Run only when that could never be satisfied, with the reason:
    - a column that doesn't exist (its result would be "missing" forever);
    - one in a different pass (conversation vs message/step, batch vs sequential) — the passes
      never share results, so the dependent would grade without it or never run;
    - a cycle (`_topo_sort` would silently fall back to arbitrary order).
    Structural checks don't read dependencies, so they can't have `run_if`."""
    deps = list(dict.fromkeys([*(config.get("depends_on") or []), *conditions.columns(config.get("run_if"))]))
    if kind == "structural" and config.get("run_if"):
        raise HTTPException(status_code=400, detail="run_if applies to llm_judge columns only")
    if not deps:
        return
    if own_score_name and own_score_name in deps:
        raise HTTPException(status_code=400, detail="a column cannot depend on itself")
    known = {e.score_name: e for e in repo.evaluators_list(s, project_id)}
    missing = [n for n in deps if n not in known]
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"depends_on/run_if reads {missing}, which are not columns here; existing: {sorted(known)}",
        )
    mine = _pass_of(level, config)
    other = {n: _pass_of(known[n].level, known[n].config or {}) for n in deps}
    wrong = {n: p for n, p in other.items() if p != mine}
    if wrong:
        raise HTTPException(
            status_code=400,
            detail=(
                f"this column runs in the {mine} pass but {', '.join(f'{n} ({p})' for n, p in wrong.items())} "
                f"run in another; passes don't share results, so the dependency could never be read. "
                f"Give both the same level group (conversation vs message/step) and execution_mode."
            ),
        )
    # a cycle through the existing graph back to this column
    graph = {n: list((e.config or {}).get("depends_on") or []) for n, e in known.items()}
    if own_score_name:
        graph[own_score_name] = deps
        seen, stack = set(), list(deps)
        while stack:
            n = stack.pop()
            if n == own_score_name:
                raise HTTPException(status_code=400, detail=f"depends_on makes a cycle through {own_score_name}")
            if n not in seen:
                seen.add(n)
                stack.extend(graph.get(n, []))


def _stamp_advanced(config: dict[str, Any]) -> dict[str, Any]:
    """Recompute `is_advanced` + `template_variables` from the judge prompt — the single server-
    side source of truth. A prompt containing any `@VARIABLE` makes the column advanced (routes to
    the template resolver); without one it's a plain rubric. Promptless (structural) configs pass
    through untouched."""
    prompt = config.get("prompt")
    if not isinstance(prompt, str):
        return config
    refs = extract_template_variables(prompt)
    return {**config, "template_variables": refs, "is_advanced": bool(refs)}


def _evaluator_dict(e: Evaluator) -> dict[str, Any]:
    return {
        "id": e.id,
        "revision": e.revision,
        "name": e.name,
        "description": e.description,
        "kind": e.kind,
        "score_name": e.score_name,
        "level": e.level,
        "enabled": e.enabled,
        "target_agent": e.target_agent,
        "target_env": e.target_env,
        "sampling": e.sampling,
        "config": e.config or {},
        "created_at": e.created_at.isoformat() if e.created_at else None,
    }


class EvaluatorCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=400)
    kind: str = "llm_judge"
    level: str = "AGENT_RUN"
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)
    score_name: str = Field(default="", max_length=80)


class EvaluatorUpdate(BaseModel):
    expected_revision: int | None = Field(default=None, ge=1, strict=True)
    restore_revision: int | None = Field(default=None, ge=1, strict=True)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=400)
    level: str | None = None
    enabled: bool | None = None
    config: dict[str, Any] | None = None
    target_agent: str | None = Field(default=None, max_length=80)
    target_env: str | None = Field(default=None, max_length=32)
    sampling: float | None = Field(default=None, ge=0.0, le=1.0)


class GenerateRequest(BaseModel):
    description: str = Field(min_length=3, max_length=2000)


class ResolveRequest(BaseModel):
    """Live-preview request: resolve an advanced `@VARIABLE` prompt against one real item."""

    prompt: str = Field(default="", max_length=20000)
    level: str = "AGENT_RUN"
    thread_id: str = ""
    trace_id: str = ""
    span_id: str = ""


@router.get("/evaluators")
async def list_evaluators(project_id: str = Depends(get_project_id)) -> list[dict]:
    def work():
        with SyncSessionLocal() as s:
            return [_evaluator_dict(e) for e in repo.evaluators_list(s, project_id)]

    return await run_in_threadpool(work)


@router.get("/evaluators/models")
async def list_judge_models(project_id: str = Depends(get_project_id)) -> dict:
    """Every model picker's list — the built-in models (verified against OpenRouter when
    reachable) plus the ones this workspace added (`project_models`) — and the project default
    used when a column doesn't pick one."""

    def work():
        with SyncSessionLocal() as s:
            added = repo.project_models_list(s, project_id)
        with provider.use_project_key(project_id):
            return provider.picker_models(added)

    models = await run_in_threadpool(work)
    def defaults():
        with provider.use_project_key(project_id):
            return provider.default_column_model_id()

    # `default` = what a new column starts on (Jev when reachable); `text_default` = what an LLM
    # column with no model runs on, and what pickers needing a text model should label "Default".
    return {"default": await run_in_threadpool(defaults), "text_default": default_model_id(), "models": models}


@router.get("/evaluators/cost")
async def evaluator_cost(
    days: int = 30, project_id: str = Depends(get_project_id),
    start: datetime | None = None, end: datetime | None = None,
) -> dict:
    """Per-evaluator LLM-judge cost over the last `days`: token counts + USD cents (priced from
    OpenRouter when reachable, else a static fallback table — see `provider.model_pricing`).
    Includes a project summary with `traces_in_window` so the UI can show $/1k-traces.
    Each model's tokens are priced at that model's price; `model` is the latest one used.

    Shape: `{evaluators: {<score_name>: {runs, input_tokens, output_tokens, total_tokens,
    cost_usd_cents, model}}, summary: {days, traces_in_window, total_runs, total_input_tokens,
    total_output_tokens, total_cost_usd_cents}}`."""
    days = max(1, min(int(days), 365))
    period = bounds(start, end)
    by_model = await async_reader.evaluator_cost(project_id, days, **period)
    traces = await async_reader.traces_in_window(project_id, days, **period)

    usage = ("runs", "input_tokens", "output_tokens", "total_tokens")
    evaluators: dict[str, dict] = {}
    total_in = total_out = total_runs = total_cents = 0
    with provider.use_project_key(project_id):
        for r in by_model:
            c = evaluators.setdefault(r["name"], dict.fromkeys((*usage, "cost_usd_cents"), 0))
            for k in usage:
                c[k] += r[k]
            c["cost_usd_cents"] += 100 * estimate_cost_usd(
                r["model"], r["input_tokens"], r["output_tokens"]
            )
            if not provider.has_known_price(r["model"]):
                c["unpriced_runs"] = c.get("unpriced_runs", 0) + r["runs"]
            if "model" in c:
                c.setdefault("models", [c["model"]]).append(r["model"])
            c["model"] = r["model"]
    for c in evaluators.values():
        # Once per evaluator: rounding each model's share would drop the sub-cent ones.
        c["cost_usd_cents"] = round(c["cost_usd_cents"])
        total_runs += c["runs"]
        total_in += c["input_tokens"]
        total_out += c["output_tokens"]
        total_cents += c["cost_usd_cents"]
    return {
        "evaluators": evaluators,
        "summary": {
            "days": days,
            "traces_in_window": traces,
            "total_runs": total_runs,
            "total_input_tokens": total_in,
            "total_output_tokens": total_out,
            "total_cost_usd_cents": total_cents,
        },
    }


@router.get("/evaluators/templates")
async def list_templates(project_id: str = Depends(get_project_id)) -> list[dict]:
    """The browse library: every catalog template, flagged with whether this project already
    has it installed (matched by score_name)."""

    def work():
        with SyncSessionLocal() as s:
            installed = repo.evaluator_score_names(s, project_id)
        return [{**t, "installed": t["score_name"] in installed} for t in TEMPLATES]

    return await run_in_threadpool(work)


@router.get("/evaluators/template-variables/{level}")
async def template_variables(level: str, project_id: str = Depends(get_project_id)) -> list[dict]:
    """The advanced-mode `@VARIABLE`s available at `level` (name/description/type/props) — drives
    the editor's autocomplete + 'Available variables: N' count. Level-filtered server-side."""
    return variables_for_level_json(level)


@router.post("/evaluators/resolve")
async def resolve_prompt(
    body: ResolveRequest, project_id: str = Depends(get_project_id)
) -> dict:
    """Resolve an advanced `@VARIABLE` prompt against a real conversation/turn/step for the live
    preview — the SAME context builder + resolver the run path uses, minus the LLM call. Returns
    the resolved text plus which variables were used / missing (drives the green/amber badges)."""
    level = body.level if body.level in VALID_LEVELS else "AGENT_RUN"
    thread_id = body.thread_id or body.trace_id
    spans = await async_reader.thread_spans_full(project_id, thread_id) if thread_id else []
    wanted = extract_template_variables(body.prompt)
    # The rolling summary backs @ROLLING_SUMMARY and substitutes for @HISTORY/@MESSAGES so the
    # preview matches what the run path grades (run==preview parity); falls back to the raw
    # transcript when no summary exists.
    base_names = {w.split(".", 1)[0] for w in wanted}
    history_override = None
    if thread_id and "ROLLING_SUMMARY" in base_names:
        from tracely.services.rolling_summary_service import RollingSummaryService

        history_override = await run_in_threadpool(
            RollingSummaryService.history_override,
            project_id,
            thread_id,
            # same cut as the run path: a message/step judge reads the summary as of its own turn
            "" if level == "CONVERSATION" or not body.trace_id else body.trace_id,
        )
    declared_agents = None
    if thread_id and "AGENTS" in base_names:
        from tracely.services.conversation_agents_service import ConversationAgentsService

        declared_agents = await run_in_threadpool(
            ConversationAgentsService.for_thread, project_id, thread_id
        )
    context = build_context(
        level,
        thread_spans=spans,
        current_trace_id=body.trace_id or thread_id,
        current_span_id=body.span_id or None,
        wanted_vars=wanted,
        history_override=history_override,
        declared_agents=declared_agents,
    )
    resolved = template_resolver.resolve(body.prompt, context)
    return {
        "resolved_prompt": resolved.resolved_text,
        "variables_used": resolved.variables_used,
        "variables_missing": resolved.variables_missing,
        "level": level,
    }


@router.post("/evaluators/generate")
async def generate_evaluator(
    body: GenerateRequest, project_id: str = Depends(get_project_id)
) -> dict:
    """Natural-language description → a draft evaluator config (the UI pre-fills the manual
    form with it; nothing is persisted here)."""
    with provider.use_project_key(project_id):
        enabled = llm_enabled()
    if not enabled:
        raise HTTPException(
            status_code=503,
            detail="AI generation needs this workspace's OpenRouter key. Add one in "
            "Settings -> OpenRouter key.",
        )
    try:
        return await run_in_threadpool(generate_evaluator_config, body.description, project_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"generation failed: {exc}") from None


@router.post("/evaluators")
async def create_evaluator(
    body: EvaluatorCreate, principal: Principal = Depends(get_principal)
) -> dict:
    project_id = principal.project_id
    if body.kind not in VALID_KINDS:
        raise HTTPException(status_code=400, detail=f"kind must be one of {sorted(VALID_KINDS)}")
    if body.level not in VALID_LEVELS:
        raise HTTPException(status_code=400, detail=f"level must be one of {sorted(VALID_LEVELS)}")
    if body.score_name.strip().startswith(SCENARIO_SCORE_PREFIX):
        # The gate writes its own checks under this prefix and nothing guards those names from a
        # column's flags: an advisory column named `tracely.scenario.attack` would turn every
        # successful attack into an advisory FAIL, and the gate green.
        raise HTTPException(
            status_code=400,
            detail=f"score names starting with {SCENARIO_SCORE_PREFIX!r} are reserved for scenario checks",
        )

    if body.kind == code_checks.KIND:
        _require_code_author(principal)
    config = _with_condition_deps(_stamp_advanced(body.config or {}))
    _validate_evaluator(body.kind, body.level, config)
    if body.kind == code_checks.KIND and body.enabled:
        _require_sandbox()

    def work():
        with SyncSessionLocal() as s:
            _check_dependencies(s, project_id, body.kind, body.level, config)
            e = repo.evaluator_create(
                s, project_id,
                name=body.name, description=body.description, kind=body.kind,
                level=body.level, enabled=body.enabled, config=config,
                score_name=body.score_name,
            )
            note(target=e.name, revision=e.revision)
            return _evaluator_dict(e)

    return await run_in_threadpool(work)


@router.get("/evaluators/{evaluator_id}/versions")
async def evaluator_versions(
    evaluator_id: str, before: int | None = None, principal: Principal = Depends(require_user),
) -> dict:
    """Newest first, without exposing historical prompts to ingest keys."""
    def work():
        with SyncSessionLocal() as s:
            e = repo.evaluator_get(s, principal.project_id, evaluator_id)
            if not e:
                raise HTTPException(404, "Evaluator not found in this workspace.")
            return {"current": e.revision, "versions": repo.evaluator_history(s, e, before)}

    return await run_in_threadpool(work)


@router.patch("/evaluators/{evaluator_id}")
async def update_evaluator(
    evaluator_id: str, body: EvaluatorUpdate, principal: Principal = Depends(get_principal)
) -> dict:
    project_id = principal.project_id
    if body.level is not None and body.level not in VALID_LEVELS:
        raise HTTPException(status_code=400, detail=f"level must be one of {sorted(VALID_LEVELS)}")

    def work():
        with SyncSessionLocal() as s:
            patch = body.model_dump(exclude_unset=True, exclude={"expected_revision", "restore_revision"})
            existing = repo.evaluator_for_update(s, project_id, evaluator_id)
            if existing is None:
                return None
            if existing.kind == code_checks.KIND:
                _require_code_author(principal)
            if body.expected_revision is not None and existing.revision != body.expected_revision:
                raise HTTPException(409, "The evaluator changed. Reload before editing it again.")
            if body.restore_revision is not None:
                if principal.role not in USER_ROLES:
                    raise HTTPException(403, "Restoring a version requires a signed-in user.")
                if body.expected_revision is None or patch or body.restore_revision == existing.revision:
                    raise HTTPException(422, "Choose an earlier version and supply the current revision.")
                patch = repo.evaluator_revision(s, existing, body.restore_revision)
                if patch is None:
                    raise HTTPException(404, "Version not found.")
            if any(value is None for value in patch.values()):
                raise HTTPException(422, "Evaluator fields cannot be null.")
            # Only recompute advanced-ness when the config (hence the prompt) is actually being
            # changed — an untouched config must not be clobbered by exclude_unset.
            if body.restore_revision is None and isinstance(patch.get("config"), dict):
                patch["config"] = _with_condition_deps(_stamp_advanced(patch["config"]))
            _validate_evaluator(
                existing.kind,
                patch.get("level", existing.level),
                patch.get("config", existing.config or {}),
            )
            _check_dependencies(
                s, project_id, existing.kind, patch.get("level", existing.level),
                patch.get("config", existing.config or {}), existing.score_name,
            )
            # Switching one OFF, or editing one that is off, stays possible without a sandbox.
            if existing.kind == code_checks.KIND and patch.get("enabled", existing.enabled):
                _require_sandbox()
            level_changed = "level" in patch and patch["level"] != existing.level
            # Edits that delete a column's history or stop its FAILs from failing traces and
            # gates need a signed-in user: a key leaked from CI must cost traces, not quietly
            # loosen the gate. A move retracts every verdict the column produced (below), the
            # effect DELETE refuses an ingest key for. Adding and tightening columns stays open
            # to the key (MCP `update_evaluator`).
            was_advisory = (existing.config or {}).get("advisory") is True
            loosened = [
                why
                for why, hit in (
                    ("changing an evaluator's level deletes its scores", level_changed),
                    (
                        "disabling an evaluator stops its FAILs from failing anything",
                        patch.get("enabled") is False and existing.enabled,
                    ),
                    (
                        "making an evaluator advisory stops its FAILs from failing anything",
                        isinstance(patch.get("config"), dict)
                        and patch["config"].get("advisory") is True
                        and not was_advisory,
                    ),
                )
                if hit
            ]
            if loosened and principal.role not in USER_ROLES:
                raise HTTPException(
                    status_code=403,
                    detail=f"{'; '.join(loosened)}, so it needs a signed-in user, not an ingest key",
                )
            current = repo.evaluator_revision(s, existing, existing.revision)
            changed = sorted(k for k, v in patch.items() if current[k] != v)
            e = repo.evaluator_update(s, existing, patch, restored_from=body.restore_revision)
            # Field names, never values: a config holds the prompt.
            note(target=e.name, revision=e.revision, changed=changed)
            if body.restore_revision is not None:
                note(restored_from=body.restore_revision)
            return _evaluator_dict(e), level_changed

    res = await run_in_threadpool(work)
    if res is None:
        raise HTTPException(status_code=404, detail="evaluator not found")
    out, level_changed = res
    if level_changed:
        # Scores at the old level address items the column no longer grades (a turn-level row
        # left behind by a move to SPAN, …): nothing would ever replace them. Re-grade to refill.
        await run_in_threadpool(_retract_scores, project_id, out["score_name"])
    return out


@router.delete("/evaluators/{evaluator_id}", dependencies=[Depends(require_user)])
async def delete_evaluator(
    evaluator_id: str, project_id: str = Depends(get_project_id)
) -> dict:
    def work():
        with SyncSessionLocal() as s:
            existing = repo.evaluator_get(s, project_id, evaluator_id)
            if existing is None:
                return None
            name, score_name = existing.name, existing.score_name
            if not repo.evaluator_delete(s, project_id, evaluator_id):
                return None
            note(target=name)
            return score_name

    score_name = await run_in_threadpool(work)
    if score_name is None:
        raise HTTPException(status_code=404, detail="evaluator not found")
    # Deleting a column deletes its verdicts: left in place they kept failing traces for the 90-day
    # TTL (and a deleted ADVISORY column's FAILs started counting as real ones).
    await run_in_threadpool(_retract_scores, project_id, score_name)
    return {"deleted": evaluator_id}


def _retract_scores(project_id: str, score_name: str) -> None:
    from tracely.infrastructure.spans import ScoreWriter

    try:
        ScoreWriter().retract_evaluator(project_id, score_name)
    except Exception as exc:  # noqa: BLE001 — the column is gone either way; log, don't 500
        import structlog

        structlog.get_logger().warning("evaluator_score_retract_failed", name=score_name, error=str(exc))


class CodeTestRequest(BaseModel):
    level: str = "AGENT_RUN"
    config: dict[str, Any]


# A batch of test items can take its full budget, and the worker may be mid-task when it arrives.
CODE_TEST_TIMEOUT_S = 90


@router.get("/evaluators/code")
async def code_evaluators_available(project_id: str = Depends(get_project_id)) -> dict:
    """Whether code evaluators can run here, and why not when they can't."""
    ok = code_eval_service.available()
    return {"available": ok, "detail": "" if ok else code_eval_service.UNAVAILABLE}


@router.post("/evaluators/code/test")
async def test_code_evaluator(
    body: CodeTestRequest, principal: Principal = Depends(require_user)
) -> dict:
    """Run a draft on the latest real items, in the sandbox. Nothing is saved: no score, no alert.
    One row per item: what came back, the error if there was one, and the time it took."""
    _require_code_author(principal)
    _validate_evaluator(code_checks.KIND, body.level, body.config)
    _require_sandbox()
    pid = principal.project_id
    conversation = body.level == "CONVERSATION"
    targets: dict[str, dict] = {}
    for c in await async_reader.agent_trace_ids(pid, "", limit=50):
        targets.setdefault(c["thread"] if conversation else c["trace_id"], {
            "trace_id": "" if conversation else c["trace_id"], "thread_id": c["thread"], "ids": ["draft"],
        })
    if not targets:
        return {"rows": []}
    draft = {"id": "draft", "kind": code_checks.KIND, "score_name": "draft", "level": body.level, "config": body.config}
    job = code_eval_service.new_job()
    try:
        await run_in_threadpool(code_eval_service.enqueue, pid, list(targets.values()), job, draft)
    except code_eval_service.TooManyRuns as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    rows = []
    async for frame in code_eval_service.stream(pid, job, CODE_TEST_TIMEOUT_S):
        if frame["type"] == "row":
            rows.append(frame["row"])
        elif frame["type"] == "error":
            raise HTTPException(status_code=502, detail="The sandbox failed to run the test. Try again.")
        elif frame["type"] == "timeout":
            raise HTTPException(status_code=504, detail="The worker is busy. Try again in a moment.")
    return {"rows": rows}


class PlaygroundRequest(BaseModel):
    evaluator_id: str = Field(default="", max_length=80)
    kind: str = "llm_judge"
    level: str = "AGENT_RUN"
    config: dict[str, Any]
    limit: int = Field(default=3, ge=1, le=5)
    versions: tuple[int, int] | None = None
    # An empty sample always means estimate. Running requires an explicit, matching estimate.
    sample: str = Field(default="", max_length=64)
    trace_ids: list[str] = Field(default_factory=list, max_length=5)


@router.post("/evaluators/playground")
async def evaluator_playground(
    body: PlaygroundRequest, principal: Principal = Depends(require_user)
) -> dict:
    """Estimate or test a draft. No score, recording, alert, or evaluator is created."""
    from tracely.services.evaluator_playground import compare

    pid = principal.project_id
    if body.kind not in VALID_KINDS or body.level not in VALID_LEVELS:
        raise HTTPException(400, "Unknown evaluator kind or level.")
    if body.kind == code_checks.KIND:
        raise HTTPException(400, "Test a code evaluator with POST /api/evaluators/code/test.")
    if body.versions and (not body.evaluator_id or len(set(body.versions)) != 2 or min(body.versions) < 1):
        raise HTTPException(400, "Choose two distinct saved versions of one evaluator.")
    conversation = body.level == "CONVERSATION"
    candidates = await async_reader.agent_trace_ids(pid, "", limit=100)
    if body.sample:
        by_id = {c["trace_id"]: c for c in candidates}
        if not body.trace_ids or any(t not in by_id for t in body.trace_ids):
            raise HTTPException(409, "The sample changed. Estimate again.")
        candidates = [by_id[t] for t in body.trace_ids]
    address = "thread" if conversation else "trace_id"
    distinct = {}
    for c in candidates:
        distinct.setdefault(c[address], c)
    items = list(distinct.values())[:body.limit]

    def lookup():
        with SyncSessionLocal() as s:
            name = ""
            configs = [body.config]
            if body.evaluator_id:
                current = repo.evaluator_get(s, pid, body.evaluator_id)
                if not current or current.kind != body.kind:
                    raise HTTPException(404, "Evaluator not found in this workspace.")
                name = current.score_name
                if body.versions:
                    configs = []
                    for revision in body.versions:
                        snapshot = repo.evaluator_revision(s, current, revision)
                        if not snapshot:
                            raise HTTPException(404, "Version not found.")
                        if snapshot["level"] != body.level:
                            raise HTTPException(400, "Choose two versions at the same evaluation level.")
                        configs.append(snapshot["config"])
            for i, raw in enumerate(configs):
                # Replay saved definitions exactly as the online runner loads them.
                config = repo._flat_config(raw)
                if not body.versions:
                    config = _with_condition_deps(_stamp_advanced(config))
                _validate_evaluator(body.kind, body.level, config)
                if str(config.get("execution_mode", "")).lower() == "sequential":
                    raise HTTPException(400, "The playground supports independent batch grades only.")
                if (body.kind == "llm_judge"
                        and not decision.is_decision_output(config.get("output_type", "score"))
                        and not str(config.get("prompt") or "").strip()):
                    raise HTTPException(400, "A prompt is required before estimating.")
                _check_dependencies(s, pid, body.kind, body.level, config, name)
                configs[i] = config
            labels = {}
            if name:
                for item in items:
                    for label in repo.score_annotations_for_trace(
                        s, pid, trace_id="" if conversation else item["trace_id"],
                        session_id=item["thread"] if conversation else "",
                        labeled_by=principal.user_id or "default",
                    ):
                        if label.score_name == name and label.evaluation_level == body.level:
                            key = (label.trace_id, label.session_id, label.observation_id)
                            labels[key] = label.human_verdict
            return name, labels, configs

    name, labels, configs = await run_in_threadpool(lookup)
    reader = async_reader.conversation_scores_by_thread if conversation else async_reader.scores_by_trace
    scores = await reader(pid, [item[address] for item in items])
    try:
        result = await run_in_threadpool(
            compare, pid, body.kind, body.level, configs, name, items, scores, labels, body.sample,
            body.evaluator_id, body.versions,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if result is None:
        raise HTTPException(409, "Workspace, sample, draft or pricing changed. Estimate again.")
    return result
