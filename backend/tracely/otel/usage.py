"""Token usage + model parameter extraction.

`_usage` returns an additive token map; `usage_details` is summed leaf-wise downstream
(`arraySum(mapValues(usage_details))` in reads/gate), so it must hold only *non-overlapping*
counts (`input` + `output`). `total` is stored only as a fallback when neither component is
present (else it would double-count). Reasoning/cache breakdowns are subsets of input/output
(and provider-dependent — §13), so they stay out of this map and ride along in `metadata`.

Cache counts are normalized by `_cache_usage` onto two canonical metadata keys
(`CACHE_READ_KEY` / `CACHE_WRITE_KEY`) — the one place every reader, the cost and both span stores
look. `input` is normalized to *include* them (the OpenAI / OTel convention) so cost can price the
uncached remainder; Anthropic's raw API reports them beside `input_tokens` instead.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from tracely.otel.attributes import _first, _ns_to_dt
from tracely.otel.messages import _as_obj, _parse_litellm_attr
from tracely.otel.types import EMBEDDING, GENERATION, THINKING, map_observation_type


CACHE_READ_KEY = "tracely.usage.cache_read_tokens"
CACHE_WRITE_KEY = "tracely.usage.cache_write_tokens"

_CACHE_READ_KEYS = [
    "gen_ai.usage.cache_read_input_tokens",  # OpenLLMetry + our SDK
    "gen_ai.usage.cache_read.input_tokens",  # OTel GenAI semconv
    "gen_ai.usage.cached_input_tokens",
    "llm.token_count.prompt_details.cache_read",  # OpenInference
    "llm.openai.usage.cache_read_input_tokens",  # LiteLLM (Anthropic route)
    "llm.openai.usage.prompt_tokens_details.cached_tokens",  # LiteLLM (OpenAI route)
    "ai.usage.cachedInputTokens",  # Vercel AI SDK
    CACHE_READ_KEY,  # sent under our own canonical name; read like any other, as an integer
]
_CACHE_WRITE_KEYS = [
    "gen_ai.usage.cache_creation_input_tokens",
    "gen_ai.usage.cache_creation.input_tokens",
    "llm.token_count.prompt_details.cache_write",
    "llm.openai.usage.cache_creation_input_tokens",
    CACHE_WRITE_KEY,
]


# Vercel AI SDK 4 to 6: the span around a whole call. Each model request inside it is a child of its
# own (`ai.generateText.doGenerate`) that reports its own tokens.
_VERCEL_OUTER_OPS = {"ai.generateText", "ai.streamText", "ai.generateObject", "ai.streamObject"}


def _repeats_children(attrs: dict[str, Any]) -> bool:
    """A span whose token counts are the total of the model calls under it.

    ponytail: spans are mapped one at a time, so this trusts the operation name. An agent span that
    reports usage with no model call under it (a remote agent) loses its count."""
    if str(attrs.get("gen_ai.operation.name") or "").lower() == "invoke_agent":
        return True
    return _first(attrs, ["ai.operationId", "operation.name"]) in _VERCEL_OUTER_OPS


def _llm_attrs(attrs: dict[str, Any]) -> dict[str, Any] | None:
    """`attrs` with LiteLLM's packed usage lifted flat, or None for a span whose counts belong to
    its GENERATION children: explicitly typed as non-LLM, or a known wrapper around model calls."""
    # When the user explicitly set the span's observation type to something non-LLM (AGENT, CHAIN,
    # THINKING, TOOL, etc.), skip auto-extracting `gen_ai.*`/`llm.*` token counts. Callbacks like
    # LiteLLM's `otel` dump completion attrs onto the CURRENT span — if that's an enclosing AGENT
    # wrapper, we'd double-count tokens (parent + each GENERATION child).
    explicit = _first(attrs, ["tracely.observation.type", "langfuse.observation.type"])
    if explicit and str(explicit).upper() not in {GENERATION, EMBEDDING}:
        return None
    if not explicit and _repeats_children(attrs):
        return None
    # LiteLLM's `otel` callback packs the usage dict as a Python-repr string under `llm.openai.usage`
    # (e.g. "{'prompt_tokens':274,'completion_tokens':66,'total_tokens':340,...}"). Lift those fields
    # into the attrs map first so the lookups below pick them up like a normal flat key/value.
    raw_usage = attrs.get("llm.openai.usage")
    if raw_usage and isinstance(raw_usage, str):
        # `_parse_litellm_attr`, not a quote-swap + json.loads: the repr routinely contains
        # Python literals (`'completion_tokens_details': None`) that are not valid JSON, and the
        # naive parse raised on them — silently dropping every token count for the span.
        parsed_usage = _parse_litellm_attr(raw_usage)
        if isinstance(parsed_usage, dict):
            attrs = {**attrs, **{f"llm.openai.usage.{k}": v for k, v in parsed_usage.items()}}
            details = parsed_usage.get("prompt_tokens_details")
            if isinstance(details, dict):
                attrs = {
                    **attrs,
                    **{f"llm.openai.usage.prompt_tokens_details.{k}": v for k, v in details.items()},
                }
    return attrs


def _int_or_none(v: Any) -> int | None:
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _cache_usage(attrs: dict[str, Any]) -> dict[str, int]:
    """`{CACHE_READ_KEY: n, CACHE_WRITE_KEY: n}` (non-zero entries only) — prompt-cache reads and
    writes under whichever convention the instrumentor used."""
    lifted = _llm_attrs(attrs)
    if lifted is None:
        return {}
    out: dict[str, int] = {}
    for key, names in ((CACHE_READ_KEY, _CACHE_READ_KEYS), (CACHE_WRITE_KEY, _CACHE_WRITE_KEYS)):
        n = _int_or_none(_first(lifted, names))
        if n:
            out[key] = n
    return out


def _thinking_usage(attrs: dict[str, Any]) -> dict[str, int]:
    """A THINKING span's own tokens: the reasoning a model produced as its own step
    (`tracely.thinking()` + `set_usage(th, thinking_tokens=…)`), billed as output. Only
    `gen_ai.usage.reasoning_tokens` is read; every other count on the span stays ignored, as on any
    non-LLM span (a callback stamping its LLM child's counts on an enclosing span is the double
    count that rule exists to stop). Priced only when the span names its model."""
    n = _int_or_none(attrs.get("gen_ai.usage.reasoning_tokens"))
    return {"output": n} if n is not None else {}


def _usage(attrs: dict[str, Any]) -> dict[str, int]:
    if map_observation_type(attrs) == THINKING:
        return _thinking_usage(attrs)
    out: dict[str, int] = {}
    lifted = _llm_attrs(attrs)
    if lifted is None:
        return out
    attrs = lifted
    inp = _first(attrs, [
        "gen_ai.usage.input_tokens",
        "gen_ai.usage.prompt_tokens",
        "llm.token_count.prompt",
        "llm.openai.usage.prompt_tokens",
        # Vercel AI SDK (v4 `promptTokens` / v5 `inputTokens`)
        "ai.usage.promptTokens",
        "ai.usage.inputTokens",
    ])
    outp = _first(attrs, [
        "gen_ai.usage.output_tokens",
        "gen_ai.usage.completion_tokens",
        "llm.token_count.completion",
        "llm.openai.usage.completion_tokens",
        "ai.usage.completionTokens",
        "ai.usage.outputTokens",
    ])
    total = _first(attrs, [
        "gen_ai.usage.total_tokens", "llm.token_count.total", "llm.openai.usage.total_tokens",
    ])
    for name, v in (("input", inp), ("output", outp)):
        if v is not None:
            try:
                out[name] = int(v)
            except (TypeError, ValueError):
                pass
    # Anthropic's raw API reports cache reads/writes BESIDE input_tokens; everyone else folds them
    # in. Normalize to "included" so the cost can price the uncached remainder at the full rate.
    # ponytail: heuristic — cache > input can only mean "beside"; an Anthropic span whose uncached
    # input outweighs its cache reads is read as "included". Our SDK reports the included total.
    cache = sum(_cache_usage(attrs).values())
    if "input" in out and cache > out["input"]:
        out["input"] += cache
    if total is not None and "input" not in out and "output" not in out:
        try:
            out["total"] = int(total)
        except (TypeError, ValueError):
            pass
    return out


def _invocation_model(attrs: dict[str, Any]) -> str:
    """The model out of OpenInference's `llm.invocation_parameters` blob.

    Some instrumentor code paths (the OpenAI one, on a plain `ChatCompletion`) emit no
    `llm.model_name` at all and put the model only in here — leaving `model_id` empty, which
    costs the Model column and every cost calculation that keys off it.
    """
    inv = _as_obj(attrs.get("llm.invocation_parameters"))
    if isinstance(inv, dict):
        model = inv.get("model")
        if isinstance(model, str) and model.strip():
            return model.strip()
    return ""


def _model_parameters(attrs: dict[str, Any]) -> str:
    """Sampling params as JSON. Merges OTel `gen_ai.request.*` with OpenInference's single-blob
    `llm.invocation_parameters` (JSON); scalar values only, to avoid dumping nested messages."""
    params: dict[str, Any] = {}
    for k in (
        "gen_ai.request.temperature",
        "gen_ai.request.max_tokens",
        "gen_ai.request.top_p",
        "gen_ai.request.frequency_penalty",
        "gen_ai.request.presence_penalty",
        "gen_ai.request.seed",
    ):
        if k in attrs:
            params[k.rsplit(".", 1)[-1]] = attrs[k]
    inv = _as_obj(attrs.get("llm.invocation_parameters"))
    if isinstance(inv, dict):
        for k, v in inv.items():
            if isinstance(v, (str, int, float, bool)):
                params.setdefault(str(k), v)
    return json.dumps(params) if params else ""


def _completion_start(attrs: dict[str, Any]) -> datetime | None:
    """Time-to-first-token marker (R2/§8) — `tracely.completion_start_time` as epoch nanoseconds,
    if an instrumentor / the SDK emitted it. Best-effort; absent for most spans."""
    v = _first(attrs, ["tracely.completion_start_time"])
    if v is None:
        return None
    try:
        return _ns_to_dt(int(v))
    except (TypeError, ValueError):
        return None
