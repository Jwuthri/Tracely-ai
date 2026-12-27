"""Isolated, trace-derived agent experiments. There is deliberately no tool executor."""

import hashlib
import json
import math
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from tracely.api.auth import require_user
from tracely.auth import Principal
from tracely.domain.traces.spans import root_span, system_prompt
from tracely.infrastructure.llm import provider
from tracely.infrastructure.spans import TraceReader

router = APIRouter(prefix="/api")
_PATH = "/twins/{trace_id}"
_MAX_STEPS = 5
_OUTPUT = 512
# Keep only a small, closed vocabulary. Even JSON keys and tool names can contain PII.
_FIELDS = frozenset(
    "ok success status error message code result total items count amount user order id name data approved allowed".split()
)
_STATES = frozenset(
    "ok error done pending rejected denied approved failed success cancelled missing".split()
)
_WORDS = frozenset(
    "add book cancel check create delete email fetch find get invoice issue list log lookup order payment read refund search send ticket update user verify write".split()
)


def _shape(raw):
    if not raw:
        return "[empty]"
    if not isinstance(raw, str) or len(raw) > 32768:
        return "[masked]"
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return "[text]"

    def mask(v, depth):
        if depth >= 3:
            return "[nested]"
        if isinstance(v, dict):
            return {
                k if k in _FIELDS else f"field_{i}": mask(item, depth + 1)
                for i, (k, item) in enumerate(list(v.items())[:8], 1)
            }
        if isinstance(v, list):
            return [mask(item, depth + 1) for item in v[:3]]
        if isinstance(v, bool) or v is None:
            return v
        if isinstance(v, str):
            return v if v in _STATES else "[text]"
        return "[number]"

    masked = mask(value, 0)
    return masked if len(json.dumps(masked)) < 900 else "[large response]"


def _message(raw, role):
    if not isinstance(raw, str):
        return ""
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return raw
    if isinstance(data, list):
        for msg in reversed(data):
            if isinstance(msg, dict) and msg.get("role") == role:
                return msg["content"] if isinstance(msg.get("content"), str) else ""
        return ""
    return raw


def _capture(project: str, trace_id: str):
    spans = TraceReader().read_spans(project, trace_id)
    if not spans:
        raise HTTPException(404, "Trace not found.")
    if any(
        s.get("env") != "prod"
        or s.get("internal_kind")
        or s.get("name") == "emulated.turn"
        or s.get("scope_name") == "tracely.simulation"
        or str((s.get("metadata") or {}).get("tracely.sample")).lower() in {"1", "true"}
        for s in spans
    ):
        raise HTTPException(422, "Choose a production trace without internal or simulated spans.")
    root = root_span(spans)
    agents = {s.get("agent_id") for s in spans if s.get("agent_id")}
    versions = {s.get("agent_version_id") for s in spans if s.get("agent_version_id")}
    if len(agents) > 1 or len(versions) > 1:
        raise HTTPException(422, "Choose a trace with a single agent and version.")
    calls = [s for s in spans if s.get("type") == "TOOL"]
    if len(calls) > _MAX_STEPS:
        raise HTTPException(422, "Choose a shorter trace with at most five recorded tool calls.")
    history = [s for s in spans if s.get("type") == "GENERATION"]
    request = _message(root.get("input"), "user") or next(
        (text for s in history if (text := _message(s.get("input"), "user"))), ""
    )
    answer = next(
        (text for s in reversed(history) if (text := _message(s.get("output"), "assistant"))), ""
    ) or _message(root.get("output"), "assistant")
    try:
        prompt = system_prompt(spans)
    except RecursionError:
        prompt = ""
    fixtures = []
    for i, s in enumerate(calls, 1):
        name = str(s.get("name") or "")
        words = [w for w in re.findall("[a-z]+", name.lower()) if w in _WORDS][:4]
        fixtures.append(
            {
                "step": i,
                "name": name[:150],
                "alias": "_".join(words) or "operation",
                "input": _shape(s.get("input")),
                "output": _shape(s.get("output")),
                "error": s.get("level") == "ERROR",
            }
        )
    result = {
        "agent_id": next(iter(agents), ""),
        "root_name": root.get("name") or "",
        "long_tool_name": any(len(str(s.get("name") or "")) >= 150 for s in calls),
        "thread_id": next((s["conversation_id"] for s in spans if s.get("conversation_id")), trace_id),
        "version": next(iter(versions), ""),
        "model": next((s["model_id"] for s in reversed(history) if s.get("model_id")), ""),
        "prompt": prompt[:6000],
        "request": request[:3000],
        "answer": answer[:6000],
        "truncated": len(prompt) > 6000 or len(request) > 3000 or len(answer) > 6000,
        "fixtures": fixtures,
        "error": any(s.get("level") == "ERROR" for s in spans),
    }
    result["snapshot"] = _hash([project, trace_id, result])
    return result


def _hash(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


class Variant(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    snapshot: str = Field(pattern="^[a-f0-9]{64}$")
    model: str = Field(pattern="^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$", max_length=128)
    prompt: str = Field(min_length=1, max_length=6000)
    request: str = Field(min_length=1, max_length=3000)
    allowed: list[int] = Field(max_length=_MAX_STEPS)
    confirmation: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")


@router.get(_PATH)
def capture(trace_id: str, caller: Principal = Depends(require_user)):
    return _capture(caller.project_id, trace_id)


def _simulate(body, fixtures):
    # One no-argument operation per recorded call. An operation replays that exact
    # fixture once, in order. Unknown, repeated and invented calls stop the run.
    messages = [
        {
            "role": "system",
            "content": body.prompt
            + "\n\nThis is an isolated simulation. Only recorded actions are available, in their recorded order. Tool values are masked. Never claim an unavailable action succeeded.",
        },
        {"role": "user", "content": body.request},
    ]
    steps = []
    for fixture in [*fixtures, None]:
        tools = []
        if fixture and fixture["step"] in body.allowed:
            name = f"step_{fixture['step']}_{fixture['alias']}"
            tools = [
                {
                    "type": "function",
                    "function": {
                        "name": name,
                        "description": "Replay this recorded operation once with masked arguments "
                        + json.dumps(fixture["input"]),
                        "parameters": {
                            "type": "object",
                            "properties": {},
                            "additionalProperties": False,
                        },
                    },
                }
            ]
        reply = provider.run_chat(
            messages, model=body.model, tools=tools or None, max_output_tokens=_OUTPUT, timeout_s=15
        )
        calls = reply.get("tool_calls") or []
        if (
            reply.get("server_tools")
            or reply.get("invalid_tool_calls")
            or reply.get("finish_reason") in ("length", "content_filter")
        ):
            break
        if not calls:
            if not (reply.get("content") or "").strip():
                break
            return {"steps": steps, "answer": reply["content"], "status": "answered"}
        if (
            not tools
            or len(calls) != 1
            or calls[0].get("name") != name
            or calls[0].get("args") != {}
            or not calls[0].get("id")
        ):
            break
        steps.append(fixture["step"])
        messages.extend(
            [
                reply["message"],
                {
                    "role": "tool",
                    "tool_call_id": calls[0]["id"],
                    "content": json.dumps({"error": fixture["error"], "result": fixture["output"]}),
                },
            ]
        )
    return {"steps": steps, "answer": "", "status": "inconclusive"}


@router.post(_PATH)
def compare(trace_id: str, body: Variant, caller: Principal = Depends(require_user)):
    data = _capture(caller.project_id, trace_id)
    if data["snapshot"] != body.snapshot:
        raise HTTPException(409, "Trace changed. Reopen the twin.")
    fixtures = data["fixtures"]
    steps = {f["step"] for f in fixtures}
    if not set(body.allowed) <= steps or len(set(body.allowed)) != len(body.allowed):
        raise HTTPException(422, "Select only recorded operations.")
    # A blocked operation also blocks everything that depended on it.
    count = next(
        (i for i, f in enumerate(fixtures) if f["step"] not in body.allowed), len(fixtures)
    )
    calls = count + 1
    with provider.use_project_key(caller.project_id):
        if not provider.llm_enabled():
            raise HTTPException(409, "Configure a workspace OpenRouter key before testing a model.")
        rates = provider.model_pricing(body.model)
        if any(v is None or not math.isfinite(v) or v < 0 for v in rates):
            raise HTTPException(422, "Choose a model with known input and output prices.")
        # Conservative full-history estimate. No tool implementation or provider-side extensions.
        inputs = len((body.prompt + body.request).encode()) + 1024 + count * 2048
        estimate = (inputs * rates[0] + _OUTPUT * rates[1]) * calls / 1_000_000
        if estimate > 1:
            raise HTTPException(
                422, "Estimate exceeds $1. Shorten the prompt or choose a cheaper model."
            )
        token = _hash([caller.user_id, body.model_dump(exclude={"confirmation"}), rates])
        if not body.confirmation:
            return {"confirmation": token, "estimated_usd": estimate, "calls": calls}
        if body.confirmation != token:
            raise HTTPException(409, "The experiment or prices changed. Review again.")
        try:
            return _simulate(body, fixtures[:count])
        except Exception:
            raise HTTPException(
                502, "Simulation interrupted. Earlier calls may have been charged."
            ) from None
