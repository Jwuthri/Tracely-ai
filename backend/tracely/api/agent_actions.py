"""Reviewed workspace operations shared by REST discovery, MCP and chat.

The registry is deliberately static. OpenAPI supplies the live input contracts, never
permission to invoke a new endpoint. Execution re-enters the regular authenticated router.
"""

from __future__ import annotations

import io
import json
import zipfile
from collections import Counter
from pathlib import Path
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response

from tracely.api.auth import get_project_id
from tracely.api.experiment_keys import scope
from tracely.api.internal_client import api_call, api_path

router = APIRouter(prefix="/api/agent")

# Source checkouts and our Docker image ship the workflows alongside backend/.
_root = Path(__file__).resolve().parents[3]
WORKFLOWS = (
    sorted((_root / "skills").glob("tracely-*/SKILL.md"))
    if (_root / "backend" / "tracely").resolve() == Path(__file__).resolve().parents[1]
    else []
)


@router.get("/skills")
def skill_archive(_: str = Depends(get_project_id)) -> Response:
    """Download the same standalone skills registered as MCP prompts."""
    if not WORKFLOWS:
        raise HTTPException(404, "This deployment does not include workspace skills.")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in WORKFLOWS:
            archive.write(path, f"skills/{path.parent.name}/SKILL.md")
    return Response(
        out.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="tracely-skills.zip"'},
    )


# Paths relative to /api. Keep file transfers, credential management, billing changes,
# workspace destruction and assistant recursion out of the model's toolbox.
_ROUTES = """
project/ingestion GET PUT
project/ingestion/check POST
traces GET
traces/{trace_id} GET
sessions GET DELETE
sessions/count GET
sessions/{thread_id}/export GET
sessions/{thread_id} GET
sessions/{thread_id}/agents GET
sessions/{thread_id}/replay GET
sessions/{thread_id}/config POST
sessions/{thread_id}/chain-progress GET
sessions/{thread_id}/rolling-summary GET
sessions/{thread_id}/rolling-summary/by-level GET
sessions/{thread_id}/rolling-summary/generate POST
search GET
stats GET
traces/{trace_id}/promote POST
traces/{trace_id}/case GET
cases GET
cases/{case_id} GET DELETE
cases/{case_id}/expectations PATCH
cases/{case_id}/candidates GET
cases/{case_id}/compare GET
cases/backfill-artifacts POST
cases/{case_id}/recapture POST
cases/{case_id}/replay POST
gate POST
gate/simulate POST
gate/run-traces GET
gate/cases GET
gate/suite GET
gates GET
gates/{gate_id} GET
scenarios GET POST
agents/{agent_ref}/endpoint GET
project/llm-key GET
scenarios/paired POST
scenarios/import POST
scenarios/{scenario_id} PATCH DELETE
scenarios/{scenario_id}/run POST
audits/paired-preview POST
audits/catalog GET
audits/library-seeds GET
audits/import-target POST
audits GET POST
audits/{audit_id} GET PATCH DELETE
audits/{audit_id}/seeds POST
audits/{audit_id}/seeds/paired POST
audits/{audit_id}/seeds/generate POST
audits/{audit_id}/seeds/import POST
audits/{audit_id}/seeds/{seed_id}/attachments/{asset} DELETE
audits/{audit_id}/seeds/{seed_id}/variations POST
audits/{audit_id}/seeds/{seed_id} PATCH DELETE
audits/{audit_id}/runs POST
audits/{audit_id}/sweeps/{sweep_id} GET
audit-runs/{run_id} GET
audit-runs/{run_id}/cancel POST
audit-runs/{run_id}/retry-failed POST
audit-runs/{run_id}/rejudge POST
audit-runs/{run_id}/resume POST
audit-runs/{run_id}/scans POST GET
audit-runs/{run_id}/scans/{scan_id} GET
audit-runs/{run_id}/scans/{scan_id}/cancel POST
audit-rollouts/{rollout_id} GET
readiness PUT GET
twins/{trace_id} GET POST
audit-runs/{run_id}/adaptive GET POST
audit-rollouts/{rollout_id}/investigation PATCH GET POST
production-scenarios GET POST
workflow-coverage GET POST
incident-investigator GET POST
guardian GET POST
tool-contracts POST
judge-monitor GET POST
causes POST
agent-twins GET POST
scenario-library GET POST
study-history GET
study-history/import POST
study-history/schedule POST
study-history/{sid} DELETE
petri-studies POST
memory-lab POST
memory-tests POST
memory-tests/simulate POST
agent-team/minimize POST
agent-team POST
agent-team/recordings GET
agent-team/verify POST
mutations POST
shadow GET POST
shadow/preview POST
safety-rules GET POST
release-comparison GET
near-misses GET POST
near-misses/{row_id}/review POST
assurance GET
intelligent-adaptive GET
intelligent-adaptive/draft POST
intelligent-adaptive/save POST
policy-studio POST GET
policy-studio/{aid} GET
audit-safety GET
audit-frameworks GET
audit-rollouts/{rid}/remediation-lab GET POST
audit-rollouts/{rid}/remediation-lab/draft POST
campaigns/{run} GET POST
consensus GET
consensus/{rid}/{dimension} GET POST
calibration/petri GET
calibration/petri/{rid}/{dimension} GET POST DELETE
audit-rollouts/{rid}/remediation GET PATCH POST
audit-rollouts/{rollout_id}/finding GET POST PATCH
audit-inbox GET
audit-schedules GET
audits/{audit_id}/schedule GET PUT DELETE
audit-demo GET
audit-intelligence GET
clusters/rebuild POST
clusters GET DELETE
issues GET
issues/{issue_id} POST
issues/{cluster_id} GET
clusters/{cluster_id} GET
clusters/{cluster_id}/promote POST
clusters/{cluster_id}/unpromote POST
clusters/{cluster_id}/ignore POST
trends/costs/recovery POST GET
trends/library POST
onboarding/milestones GET
ops GET
metrics/query POST
dashboards GET POST
dashboards/{dashboard_id} PUT DELETE
trends GET
trends/agents GET
trends/versions GET
trends/version-metrics GET
trends/costs GET
trends/costs/budget PUT
trends/costs/price PUT
trends/releases GET
trends/investigation GET
evaluators GET POST
evaluators/models GET
evaluators/cost GET
evaluators/templates GET
evaluators/template-variables/{level} GET
evaluators/resolve POST
evaluators/generate POST
evaluators/{evaluator_id}/versions GET
evaluators/{evaluator_id} PATCH DELETE
evaluators/playground POST
evaluations/run POST
evaluations/prompt GET
sdk/operations GET
experiments POST GET
experiments/{rid}/results POST
experiments/{rid}/stop POST
experiments/{rid} GET
datasets/preview POST
datasets/diff GET
datasets POST GET
datasets/snapshot GET
experiments/{rid}/compare GET
meta-analyses/agents GET
meta-analyses/run POST
meta-analyses/agent/{agent_id} GET
meta-analyses/{analysis_id} GET DELETE
calibration GET
calibration/{score_name}/queue GET
annotations POST DELETE
incidents GET
incidents/{incident_id} PATCH
monitors GET POST
monitors/step-types GET
monitors/inputs/schema GET
monitors/inputs/sample GET
monitors/subjects GET
monitors/{monitor_id} GET PATCH DELETE
monitors/{monitor_id}/executions GET
monitors/{monitor_id}/test POST
project/ui-prefs GET PUT
project/rolling-summary-config GET PUT
project/assistant-model GET PUT
project/replay-storage GET PUT
models/catalog GET
project/models GET POST
project/models/{model_id} DELETE
billing/usage GET
"""

ACTIONS = {
    f"{method} /api/{path}"
    for path, *methods in (line.split() for line in _ROUTES.strip().splitlines())
    for method in methods
}
_PLACEHOLDER = re.compile(r"{(\w+)}")

# A few legacy routers validate plain dictionaries inside the handler.
_HINTS = {
    "POST /api/memory-lab": "Compare memory retrieval policies and leaks. Choose sqlite or redis and legacy, scoped, sticky or household for each arm.",
    "POST /api/petri-studies": "Run a built-in simulated comparison (version=1). For metamorphic refund decision consistency, settings.limit is the approval threshold in dollars. For chaos use rate, seed and fault. Omit answers for the scripted candidate.",
    "PATCH /api/incidents/{incident_id}": "Acknowledge, resolve, assign, snooze or change incident severity.",
    "GET /api/agents/{agent_ref}/endpoint": "Check whether an agent slug or id has an endpoint. No live request or credentials.",
    "GET /api/project/llm-key": "Only whether a workspace model key is configured.",
    "POST /api/metrics/query": "Read only. Example: {\"measure\":\"failure_rate\",\"days\":14,\"bucket\":\"day\",\"group_by\":[{\"dimension\":\"agent\"}]}.",
    "PUT /api/dashboards/{dashboard_id}": "Supply the full name and config, and the revision returned by GET /api/dashboards.",
    "GET /api/trends/investigation": "Use a single UTC chart day with timezone-aware start and end.",
    "GET /api/trends/releases": "Use timezone-aware timestamps in the past, no more than 90 days apart.",
    "POST /api/trends/costs/recovery": "Preview first. Supply the returned confirmation only to apply the same time window.",
    "GET /api/experiments/{rid}/compare": "Use matching dataset and grading digests. Set live=true for incomplete runs.",
    "POST /api/experiments/{rid}/results": "With a grading digest, include one score per planned evaluator.",
    "POST /api/near-misses": "Use a passing production trace and snapshot from GET /api/twins/{trace_id}. Quote before confirming.",
    "POST /api/study-history/schedule": "Use a scheduled, versioned, fixed-prompt measurement.",
    "GET /api/readiness": "Require query.agent (slug). Optional ref. Compares production and staging.",
    "POST /api/monitors": 'Supply name and condition, e.g. {"type":"trace_failed"}. To draft without sending set enabled=false and omit steps and channels.',
    "POST /api/gate": "Require agent. Optional env (ci), git_ref, pr_number, case_ids, run_id, candidates (case id to trace id), failed (case id to reason).",
    "POST /api/gate/simulate": "Require agent. Optional scenario_ids, case_ids, min_pass_rate, env, git_ref, pr_number, endpoint_url (a preview deployment on a host approved for the agent). Calls a live endpoint for a CI release check. Follow up via GET /api/gates/{gate_id}.",
    "POST /api/scenarios": "Require agent and either SCRIPTED turns (message, expect, tools) or ADVERSARIAL goal. Also accepts title, kind, max_turns, attacker_model, enabled.",
    "PATCH /api/scenarios/{scenario_id}": "Partial edit of enabled, title, kind, turns, goal, attacker_model or max_turns.",
    "POST /api/scenarios/import": "Require thread_id and agent. Optional title and enabled (false for a draft).",
    "POST /api/scenarios/{scenario_id}/run": "Optional env (ci). Calls the configured endpoint.",
    "POST /api/cases/{case_id}/recapture": "Supply trace_id.",
    "POST /api/cases/{case_id}/replay": "Optional candidate_trace_id.",
    "PATCH /api/cases/{case_id}/expectations": "Partial assertion patch, e.g. required_tools or forbidden_tools (lists), max_tool_calls (tool to count). Bumps the version.",
    "POST /api/monitors/{monitor_id}/test": "Optional subject_id. May send live notifications.",
    "POST /api/audits/import-target": "Supply agent.",
    "POST /api/audits": "Supply name, behavior, config (see audit catalog), optional agent and seeds.",
    "PATCH /api/audits/{audit_id}": "Pass changed fields only (name, behavior, agent, config). Supply complete config when replacing it.",
    "POST /api/audits/{audit_id}/seeds": "Supply instruction, optional title and tags.",
    "PATCH /api/audits/{audit_id}/seeds/{seed_id}": "Partial edit of title, instruction or enabled.",
    "POST /api/audits/{audit_id}/seeds/{seed_id}/variations": "Supply dimensions (list).",
    "POST /api/audits/{audit_id}/seeds/import": "Supply ids or tags (lists).",
    "POST /api/audits/{audit_id}/seeds/generate": "Optional n and guidance.",
    "POST /api/audits/{audit_id}/runs": (
        "For a sweep, supply target_models (2–8 distinct ids) in measure mode and reps for repetitions. "
        "Use run_audit in chat or workspace_write over MCP. Confirm the combined cap "
        "because budget_usd applies to each target."
    ),
    "POST /api/audit-runs/{run_id}/retry-failed": "Optional include_ungraded (boolean).",
    "POST /api/audit-runs/{run_id}/rejudge": "Supply budget_usd, optional judge_models and dimensions.",
    "POST /api/audit-runs/{run_id}/scans": "Supply question, answer (boolean, numeric or string), budget_usd and optional model.",
}


def _spec():
    from tracely.api.main import app

    return app.openapi()


def _operation(action: str) -> dict:
    if action not in ACTIONS:
        raise ValueError("Unknown action. Use the exact action template from workspace_actions.")
    method, path = action.split()
    return _spec()["paths"][path][method.lower()]


def discover(search: str = "", action: str = "", offset: int = 0) -> dict:
    if action:
        op = _operation(action)
        detail = {
            "action": action,
            "experiment_key_scope": scope(*action.split()),
            "summary": op["summary"],
            "description": op.get("description", ""),
            "parameters": [
                p
                for p in op.get("parameters", [])
                if p["in"] in ("path", "query")
            ],
            "requestBody": op.get("requestBody"),
            "hint": _HINTS.get(action, ""),
        }
        # Keep the response small while preserving nested and recursive schema refs.
        schemas: dict[str, Any] = {}

        def collect(value):
            if isinstance(value, dict):
                if "$ref" in value:
                    name = value["$ref"].split("/")[-1]
                    if name not in schemas:
                        schemas[name] = _spec()["components"]["schemas"][name]
                        collect(schemas[name])
                for item in value.values():
                    collect(item)
            elif isinstance(value, list):
                for item in value:
                    collect(item)

        collect(detail)
        return {**detail, "components": {"schemas": schemas}}
    aliases = {
        "alerts": "monitors",
        "alert": "monitor",
        "conversation": "session",
        "conversations": "sessions",
        "regression": "cases",
        "failures": "clusters",
        "judges": "judge",
    }
    words = [aliases.get(w, w) for w in re.findall(r"[a-z0-9]+", search.lower())]
    # Users ask to "create dataset" or "update scenario enabled". Prefer an exact
    # resource + verb match even when the route summary uses a different verb.
    verbs = {
        "create": {"POST"},
        "list": {"GET"},
        "show": {"GET"},
        "update": {"PUT", "PATCH"},
        "edit": {"PUT", "PATCH"},
        "delete": {"DELETE"},
    }
    methods = verbs.get(words[0]) if len(words) > 1 else None
    if methods:
        words = words[1:]
    # Rank by resource coverage. Descriptive words like "sqlite" should narrow
    # a search when possible, without hiding every route on a partial match.
    terms = set(words) - {"a", "the", "for", "my", "to", "in", "and", "with"}
    ranked = []
    for key in sorted(ACTIONS):
        if methods and key.split()[0] not in methods:
            continue
        summary = _operation(key)["summary"]
        primary = f"{key} {summary}".lower()
        hint = _HINTS.get(key, "").lower()
        direct = sum(word in primary for word in terms)
        hits = sum(word in primary or word in hint for word in terms)
        if hits or not terms:
            ranked.append((hits, direct, key, summary))
    ranked.sort(key=lambda item: (-item[0], -item[1]))
    matches = [
        {"action": key, "summary": summary}
        for hits, _, key, summary in ranked if hits == ranked[0][0]
    ]
    start = max(offset, 0)
    end = start + 25
    return {
        "total": len(matches),
        "items": matches[start:end],
        "next_offset": end if end < len(matches) else None,
    }


@router.get("/actions")
def actions(
    search: str = "", action: str = "", offset: int = 0, project: str = Depends(get_project_id)
):
    """Find workspace actions or inspect one exact method and path template."""
    try:
        return {"project_id": project, **discover(search, action, offset)}
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from None


def validate(
    action: str,
    ids: dict[str, str] | None = None,
    query: dict | None = None,
    body: dict | None = None,
    *,
    write: bool = False,
) -> tuple[str, str, list[str]]:
    """Check routing and required inputs before proposing or executing an action."""
    op = _operation(action)
    method, path = action.split()
    if write != (method != "GET"):
        raise ValueError("Use workspace_read for GET and workspace_write for changes.")
    ids, query = ids or {}, query or {}
    names = _PLACEHOLDER.findall(path)
    if set(ids) != set(names):
        raise ValueError(f"Expected these exact ids: {names}")
    params = {p["name"] for p in op.get("parameters", []) if p["in"] == "query"}
    if query.keys() - params:
        raise ValueError(f"Expected query keys from {sorted(params)}")
    if body is not None and "requestBody" not in op:
        raise ValueError("This action accepts no body.")
    if body is None and op.get("requestBody", {}).get("required"):
        raise ValueError("A JSON body is required. Inspect this action first.")
    if write and body is not None:
        # Fail early on missing inputs so a bad proposal never costs a confirmation.
        # Leave conditional requirements and business rules to the authenticated route.
        schema = op["requestBody"]["content"]["application/json"]["schema"]
        if "$ref" in schema:
            schema = _spec()["components"]["schemas"][schema["$ref"].split("/")[-1]]
        missing_fields = sorted(set(schema.get("required", [])) - body.keys())
        if missing_fields:
            raise ValueError(f"Missing required body fields: {missing_fields}")
    missing = [
        p["name"]
        for p in op.get("parameters", [])
        if p["in"] == "query" and p.get("required") and p["name"] not in query
    ]
    if missing:
        raise ValueError(f"Missing required query keys: {missing}")
    if action in {"POST /api/monitors", "PATCH /api/monitors/{monitor_id}"} and body is not None:
        from tracely.api.routers.monitors import MonitorCreate, MonitorUpdate, _validate_condition

        model = MonitorCreate if method == "POST" else MonitorUpdate
        monitor = model.model_validate(body)
        if monitor.condition is not None:
            try:
                _validate_condition(monitor.condition)
            except HTTPException as exc:
                raise ValueError(exc.detail) from None
    template = _PLACEHOLDER.sub("{}", path)
    values = [ids[n] for n in names]
    if action == "DELETE /api/project/models/{model_id}" and "/" in values[0]:
        # This router alone uses a path converter for OpenRouter provider/model ids.
        # Validate each half with the same segment guard as every other resource.
        values = values[0].split("/")
        if len(values) != 2:
            raise ValueError("Expected a provider/model id.")
        template = "/api/project/models/{}/{}"
    api_path(template, *values)  # validate segments before checking static route collisions
    if names:
        concrete = template.format(*values)
        if concrete in _spec()["paths"] and method.lower() in _spec()["paths"][concrete]:
            raise ValueError("Id conflicts with a reserved API path.")
    return method, template, values


def _read_page(result: Any, offset: int, max_chars: int) -> Any:
    """Page large GET responses as JSON text, even for unpaginated nested catalogs.
    The offset counts characters, never rows. Never repeat a write to get another page.
    """
    text = json.dumps(result, ensure_ascii=False)
    if not offset and len(text) <= max_chars:
        return result
    end = min(offset + max_chars, len(text))
    return {
        "truncated": True,
        "characters": len(text),
        "next_result_offset": end if end < len(text) else None,
        "preview": text[offset:end],
        **({"total_items": len(result)} if isinstance(result, list) else {}),
    }


def _study_summary(result: dict) -> dict:
    """Keep both arms and all counts when a comparison is too large for one tool reply."""
    def summarize(arm: dict | list) -> dict:
        if isinstance(arm, list):  # memory retrieval probes
            failures = [row for row in arm if row["result"] != "Match"]
            return {
                "probes": len(arm),
                "outcomes": dict(Counter(row["result"] for row in arm)),
                "failure_examples": failures[:3],
            }
        rows = arm["rows"]
        summary = {k: v for k, v in arm.items() if k != "rows"}
        summary["row_count"] = len(rows)
        if "columns" in arm:  # metamorphic study
            variants = [cell for row in rows for cell in row["variants"]]
            summary["outcomes"] = dict(Counter(cell["status"] for cell in variants))
            summary["by_variant"] = {
                name: dict(Counter(row["variants"][i]["status"] for row in rows))
                for i, name in enumerate(arm["columns"])
            }
            summary["failure_examples"] = [cell for cell in variants if cell["status"] != "Pass"][:3]
        else:  # chaos already includes aggregate counts
            summary["examples"] = rows[:3]
        return summary

    return {
        **result,
        "summarized": True,
        "baseline": summarize(result["baseline"]),
        "candidate": summarize(result["candidate"]),
    }


async def execute(
    headers: dict[str, str],
    action: str,
    ids: dict[str, str] | None = None,
    query: dict | None = None,
    body: dict | None = None,
    *,
    write: bool = False,
    result_offset: int = 0,
    max_chars: int = 30000,
) -> Any:
    method, template, values = validate(action, ids, query, body, write=write)
    if result_offset < 0 or (write and result_offset):
        raise ValueError("Only GET supports a non-negative result_offset.")
    path = action.split()[1]
    op = _operation(action)
    if any(p["name"] == "x-expected-project" for p in op.get("parameters", [])):
        # Only the authenticated project may supply this guard, never model input.
        project = headers.get("x-tracely-project")
        if not project:
            project = (await api_call(headers, "GET", "/api/agent/actions"))["project_id"]
        headers = {**headers, "x-expected-project": project}
    result = await api_call(
        headers,
        method,
        template,
        *values,
        params=query,
        json=body,
        sse=path == "/api/evaluations/run",
        ndjson=path == "/api/agent-team",
    )
    if path == "/api/agents/{agent_ref}/endpoint":
        # URLs, header values and custom bodies may all contain credentials.
        return {
            k: result[k]
            for k in ("agent_id", "configured", "has_token", "timeout_s")
            if k in result
        }
    if path.startswith("/api/monitors"):
        from tracely.api.routers.monitors import _hide_secrets

        result = _hide_secrets(result)
    if not write:
        return _read_page(result, result_offset, max_chars)
    text = json.dumps(result, ensure_ascii=False)
    if len(text) > max_chars:
        if path in ("/api/memory-lab", "/api/petri-studies"):
            return _study_summary(result)
        return {"truncated": True, "characters": len(text), "preview": text[:max_chars]}
    return result
