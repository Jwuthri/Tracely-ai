"""Span cost: token counts x the published per-model rate.

Rates are OpenRouter's catalog, not a list we maintain — these tests stub the catalog and pin the
two things that are ours: how a tracer-reported model id resolves to a catalog entry, and the
arithmetic. Before any of this existed `cost_details` was never written, so every server-side cost
figure (Trends, analytics, gate spend deltas) summed an empty map to a hard zero.
"""

from __future__ import annotations

import pytest

from tracely.domain.cost import cost_details
from tracely.infrastructure.llm import provider
from tracely.otel.usage import CACHE_READ_KEY, CACHE_WRITE_KEY, _cache_usage, _usage
from tracely.services.ingestion_service import IngestionService

# `{id: {prompt_per_mtok, completion_per_mtok}}` — the shape `_openrouter_models()` returns.
_CATALOG = {
    "openai/gpt-4o": {"name": "GPT-4o", "prompt_per_mtok": 2.5, "completion_per_mtok": 10.0},
    "openai/gpt-4o-mini": {"name": "mini", "prompt_per_mtok": 0.15, "completion_per_mtok": 0.6},
    # Dotted, the way OpenRouter spells it — Anthropic's own API says `claude-sonnet-4-5-…`.
    "anthropic/claude-sonnet-4.5": {
        "name": "s", "prompt_per_mtok": 3.0, "completion_per_mtok": 15.0,
        "cache_read_per_mtok": 0.3, "cache_write_per_mtok": 3.75,
    },
}


@pytest.fixture(autouse=True)
def catalog(monkeypatch):
    """Serve a fixed catalog and reset the derived price index between tests."""
    monkeypatch.setattr(provider, "_openrouter_models", lambda: _CATALOG)
    monkeypatch.setattr(provider, "_models_cache", {"ts": 1.0, "by_id": _CATALOG})
    monkeypatch.setattr(provider, "_price_index_cache", {"stamp": None, "idx": None})
    yield


# ── resolving a tracer-reported model id ─────────────────────────────────────


def test_full_openrouter_id_resolves():
    assert provider.resolve_rate("openai/gpt-4o") == (2.5, 10.0)


def test_bare_id_resolves_without_assuming_openai():
    """`model_pricing` prefixes bare ids with `openai/` — fine for a judge model we picked, wrong
    at ingest, where an Anthropic instrumentor reports a bare id and would price at zero."""
    assert provider.resolve_rate("claude-sonnet-4.5") == (3.0, 15.0)
    assert provider.resolve_rate("gpt-4o") == (2.5, 10.0)


def test_dot_and_dash_spellings_are_the_same_model():
    """OpenRouter lists `anthropic/claude-sonnet-4.5`; Anthropic's API — and so its instrumentor —
    reports `claude-sonnet-4-5-20250929`. Without folding the separator, no Anthropic span prices."""
    assert provider.resolve_rate("claude-sonnet-4-5-20250929") == (3.0, 15.0)
    assert provider.resolve_rate("claude-sonnet-4-5") == (3.0, 15.0)


def test_a_dated_snapshot_falls_back_to_its_base_model():
    """Providers stamp dated snapshots; `gpt-4o-2024-11-20` is priced as `gpt-4o`."""
    assert provider.resolve_rate("gpt-4o-2024-11-20") == (2.5, 10.0)
    assert provider.resolve_rate("openai/gpt-4o-2024-11-20") == (2.5, 10.0)


def test_an_openrouter_variant_tag_is_stripped():
    assert provider.resolve_rate("anthropic/claude-sonnet-4.5:batch") == (3.0, 15.0)


def test_a_more_specific_model_is_not_swallowed_by_its_prefix():
    """The classic price-table bug: `gpt-4o-mini` must not resolve to full `gpt-4o` rates."""
    assert provider.resolve_rate("gpt-4o-mini") == (0.15, 0.6)


def test_an_unknown_model_has_no_rate():
    assert provider.resolve_rate("some-local-llama-thing") is None
    assert provider.resolve_rate("") is None


# ── the arithmetic ───────────────────────────────────────────────────────────


def test_cost_is_tokens_times_rate():
    assert cost_details((2.5, 10.0), {"input": 1_000_000, "output": 100_000}) == {
        "input": 2.5,
        "output": 1.0,
    }


def test_an_unpriced_model_yields_no_cost_not_zero():
    """A 0.0 would read as 'this run was free' and silently under-report a project's spend."""
    assert cost_details(None, {"input": 1000, "output": 10}) == {}


def test_no_tokens_no_cost():
    assert cost_details((2.5, 10.0), {}) == {}
    assert cost_details((2.5, 10.0), None) == {}


def test_a_total_only_span_is_priced_at_the_input_rate():
    assert cost_details((2.5, 10.0), {"total": 1_000_000}) == {"total": 2.5}


# ── the ingest hop ───────────────────────────────────────────────────────────


def test_ingest_attaches_cost_to_generation_spans():
    events = [
        {"model_id": "gpt-4o", "usage_details": {"input": 1_000_000, "output": 1_000_000}},
        {"model_id": "gpt-4o-mini", "usage_details": {"input": 1_000_000}},
    ]
    IngestionService._attach_costs(events)
    assert events[0]["cost_details"] == {"input": 2.5, "output": 10.0}
    assert events[1]["cost_details"] == {"input": 0.15}


def test_ingest_leaves_non_llm_and_unpriced_spans_alone():
    events = [
        {"model_id": "", "usage_details": {}},                       # a TOOL span
        {"model_id": "mystery-model", "usage_details": {"input": 5}},  # not in the catalog
    ]
    IngestionService._attach_costs(events)
    assert not events[0].get("cost_details")
    assert not events[1].get("cost_details")


def test_ingest_never_overwrites_a_cost_that_was_already_reported():
    events = [{"model_id": "gpt-4o", "usage_details": {"input": 10}, "cost_details": {"input": 9.9}}]
    IngestionService._attach_costs(events)
    assert events[0]["cost_details"] == {"input": 9.9}


# ── prompt cache ─────────────────────────────────────────────────────────────


def test_cached_tokens_leave_the_input_line_and_price_at_the_cache_rate():
    # 1M input of which 800k cache reads + 100k cache writes → 100k at the full rate.
    got = cost_details(
        (3.0, 15.0), {"input": 1_000_000, "output": 0}, {"read": 800_000, "write": 100_000}, (0.3, 3.75)
    )
    assert got == {"input": 0.3, "cache_read": 0.24, "cache_write": 0.375}


def test_an_unpublished_cache_rate_prices_at_the_input_rate():
    """No discount rather than a guessed one — never under-report spend."""
    got = cost_details((2.5, 10.0), {"input": 1_000_000}, {"read": 1_000_000}, (None, None))
    assert got == {"cache_read": 2.5}


def test_a_zero_cache_rate_is_honored_as_free_not_input_rate():
    """OpenRouter publishes `"0"` (`0.0`) for free cache reads/writes — distinct from `None`
    (unpublished). `0.0` must not fall back to the full input rate."""
    got = cost_details(
        (2.5, 10.0),
        {"input": 1_000_000, "output": 100_000},
        {"read": 600_000, "write": 200_000},
        (0.0, 0.0),
    )
    assert got == {"input": 0.5, "output": 1.0}


def test_ingest_honors_zero_cache_rate_from_catalog(monkeypatch):
    catalog = {
        **_CATALOG,
        "free-cache/model": {
            "name": "fc",
            "prompt_per_mtok": 2.0,
            "completion_per_mtok": 8.0,
            "cache_read_per_mtok": 0.0,
            "cache_write_per_mtok": 0.0,
        },
    }
    monkeypatch.setattr(provider, "_openrouter_models", lambda: catalog)
    monkeypatch.setattr(provider, "_models_cache", {"ts": 2.0, "by_id": catalog})
    monkeypatch.setattr(provider, "_price_index_cache", {"stamp": None, "idx": None})
    events = [{
        "model_id": "free-cache/model",
        "usage_details": {"input": 1_000_000, "output": 500_000},
        "metadata": {CACHE_READ_KEY: "500000", CACHE_WRITE_KEY: "250000"},
    }]
    IngestionService._attach_costs(events)
    assert events[0]["cost_details"] == {"input": 0.5, "output": 4.0}


def test_resolve_cache_rate_reads_the_catalog():
    assert provider.resolve_cache_rate("claude-sonnet-4-5-20250929") == (0.3, 3.75)
    assert provider.resolve_cache_rate("gpt-4o") == (None, None)
    assert provider.resolve_cache_rate("mystery") is None


def test_ingest_prices_cache_tokens_from_canonical_metadata():
    events = [{
        "model_id": "claude-sonnet-4-5",
        "usage_details": {"input": 1_000_000},
        "metadata": {CACHE_READ_KEY: "1000000"},
    }]
    IngestionService._attach_costs(events)
    assert events[0]["cost_details"] == {"cache_read": 0.3}


def test_cache_keys_normalize_across_conventions():
    assert _cache_usage({"gen_ai.usage.cache_read_input_tokens": 5}) == {CACHE_READ_KEY: 5}
    assert _cache_usage({"ai.usage.cachedInputTokens": "7"}) == {CACHE_READ_KEY: 7}
    assert _cache_usage(
        {"llm.openai.usage": "{'prompt_tokens': 50, 'prompt_tokens_details': {'cached_tokens': 40}}"}
    ) == {CACHE_READ_KEY: 40}
    assert _cache_usage(
        {"llm.token_count.prompt_details.cache_write": 3, "tracely.observation.type": "agent"}
    ) == {}  # a non-LLM span's counts belong to its children
    assert _cache_usage({"gen_ai.usage.cache_creation_input_tokens": 0}) == {}


def test_input_beside_cache_is_folded_into_the_total_input():
    """Anthropic's raw API: input_tokens excludes cache — normalize to the inclusive total."""
    anthropic = {
        "gen_ai.usage.input_tokens": 10,
        "gen_ai.usage.output_tokens": 5,
        "gen_ai.usage.cache_read_input_tokens": 900,
        "gen_ai.usage.cache_creation_input_tokens": 90,
    }
    assert _usage(anthropic) == {"input": 1000, "output": 5}
    openai = {"gen_ai.usage.input_tokens": 1000, "gen_ai.usage.cache_read_input_tokens": 900}
    assert _usage(openai) == {"input": 1000}
    assert CACHE_WRITE_KEY in _cache_usage(anthropic)


# ── a raw attribute under the canonical name ─────────────────────────────────


def _mapped(otype: str, value: dict) -> dict:
    import json

    from tracely.otel.parser import parse_otlp_traces_json

    span = {
        "traceId": "AAAAAAAAAAAAAAAAAAAAAA==", "spanId": "AAAAAAAAAAE=", "name": "step",
        "startTimeUnixNano": "1700000000000000000", "endTimeUnixNano": "1700000001000000000",
        "attributes": [
            {"key": "tracely.observation.type", "value": {"stringValue": otype}},
            {"key": "gen_ai.request.model", "value": {"stringValue": "claude-sonnet-4-5"}},
            {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "1000000"}},
            {"key": CACHE_READ_KEY, "value": value},
        ],
    }
    body = {"resourceSpans": [{"resource": {}, "scopeSpans": [{"spans": [span]}]}]}
    return parse_otlp_traces_json(json.dumps(body).encode(), "p")[0]


@pytest.mark.parametrize("otype", ["SPAN", "GENERATION"])
@pytest.mark.parametrize("value", [{"stringValue": "1.5"}, {"stringValue": "12.0"}, {"stringValue": "lots"}])
def test_a_non_integer_canonical_cache_attribute_never_reaches_metadata(otype, value):
    """`tracely.usage.cache_read_tokens: 1.5` passed through the mapper verbatim: `_attach_costs`
    then raised on `int()` (both stores) and Postgres's rollup on `::bigint`, so the batch was
    retried six times and dropped — every other span in it with it."""
    ev = _mapped(otype, value)
    assert CACHE_READ_KEY not in ev["metadata"]
    IngestionService._attach_costs([ev])  # and pricing the batch does not raise


def test_an_integer_canonical_cache_attribute_still_counts():
    ev = _mapped("GENERATION", {"intValue": "1000000"})
    assert ev["metadata"][CACHE_READ_KEY] == "1000000"
    IngestionService._attach_costs([ev])
    assert ev["cost_details"] == {"cache_read": 0.3}


def test_a_float_canonical_cache_attribute_is_read_as_a_whole_count():
    """`doubleValue: 12.0` is how some exporters send every number; it is read like the other
    cache keys (`int()`), and stored as the integer the readers expect."""
    ev = _mapped("GENERATION", {"doubleValue": 12.0})
    assert ev["metadata"][CACHE_READ_KEY] == "12"
    IngestionService._attach_costs([ev])


def test_a_non_llm_span_keeps_no_canonical_cache_count():
    """Its counts belong to its GENERATION children; a stored copy would double-count them."""
    assert CACHE_READ_KEY not in _mapped("SPAN", {"intValue": "12"})["metadata"]


def test_the_postgres_rollup_adds_a_stored_non_count_as_zero():
    """Rows stored before the mapper fix may hold `12.0`; a strict `::bigint` failed the refresh
    (and every later batch of that trace). Twin of ClickHouse's `toUInt64OrZero`."""
    from tracely.infrastructure.spans import rollup

    assert f"nullif(g.metadata->>'{CACHE_READ_KEY}', '')::bigint" not in rollup.REFRESH
    assert f"WHEN (g.metadata->>'{CACHE_READ_KEY}') ~ '^[0-9]{{1,18}}$'" in rollup.REFRESH


# ── a reasoning step's own tokens (THINKING spans) ───────────────────────────


def _thinking_span(otype: str, usage: dict[str, int], model: str = "gpt-4o") -> dict:
    import json

    from tracely.otel.parser import parse_otlp_traces_json

    attrs = [
        {"key": "tracely.observation.type", "value": {"stringValue": otype}},
        *([{"key": "gen_ai.request.model", "value": {"stringValue": model}}] if model else []),
        *({"key": k, "value": {"intValue": str(v)}} for k, v in usage.items()),
    ]
    span = {
        "traceId": "AAAAAAAAAAAAAAAAAAAAAA==", "spanId": "AAAAAAAAAAE=", "name": "thinking",
        "startTimeUnixNano": "1700000000000000000", "endTimeUnixNano": "1700000001000000000",
        "attributes": attrs,
    }
    body = {"resourceSpans": [{"resource": {}, "scopeSpans": [{"spans": [span]}]}]}
    ev = parse_otlp_traces_json(json.dumps(body).encode(), "p")[0]
    IngestionService._attach_costs([ev])
    return ev


@pytest.mark.parametrize("otype", ["THINKING", "reasoning"])
def test_a_thinking_spans_reasoning_tokens_are_counted_and_priced(otype):
    """`tracely.thinking(model=…)` + `set_usage(th, thinking_tokens=120)` — the documented way to
    record a reasoning step — was dropped whole: a non-LLM span's counts were ignored and it had
    no `model_id`, so the step showed no tokens and cost nothing."""
    ev = _thinking_span(otype, {"gen_ai.usage.reasoning_tokens": 1_000_000})
    assert ev["type"] == "THINKING" and ev["model_id"] == "gpt-4o"
    assert ev["usage_details"] == {"output": 1_000_000}
    assert ev["cost_details"] == {"output": 10.0}  # gpt-4o output rate, $10 / Mtok
    assert ev["metadata"]["gen_ai.usage.reasoning_tokens"] == "1000000"  # the UI's breakdown


def test_a_thinking_span_counts_only_its_reasoning_tokens():
    """Every other count on a THINKING span stays ignored, as on any non-LLM span: a callback
    stamping its LLM child's counts on an enclosing span is the double count that rule stops."""
    ev = _thinking_span("THINKING", {
        "gen_ai.usage.input_tokens": 10, "gen_ai.usage.output_tokens": 500,
        "gen_ai.usage.completion_tokens": 500, "llm.token_count.completion": 500,
        "gen_ai.usage.reasoning_tokens": 100,
    })
    assert ev["usage_details"] == {"output": 100}
    usage_keys = {k for k in ev["metadata"] if k.startswith(("gen_ai.usage.", "llm.token_count."))}
    assert usage_keys == {"gen_ai.usage.reasoning_tokens"}  # the cell shows what was counted


def test_a_thinking_span_with_no_model_is_counted_but_not_priced():
    """No model, no price — never one guessed from a sibling or a parent."""
    ev = _thinking_span("THINKING", {"gen_ai.usage.reasoning_tokens": 120}, model="")
    assert ev["model_id"] == ""
    assert ev["usage_details"] == {"output": 120}
    assert not ev.get("cost_details")


def test_a_generations_reasoning_breakdown_is_not_added_to_its_output():
    """A GENERATION's `output_tokens` is the total (the OTel convention): its `reasoning_tokens`
    is a breakdown, never added on top."""
    ev = _thinking_span("GENERATION", {
        "gen_ai.usage.input_tokens": 100, "gen_ai.usage.output_tokens": 910,
        "gen_ai.usage.reasoning_tokens": 900,
    })
    assert ev["usage_details"] == {"input": 100, "output": 910}


def test_re_ingesting_a_thinking_span_gives_the_same_row():
    """Ids, tokens and cost come from the body alone, so a redelivered batch converges on the
    same row instead of adding to it."""
    first = _thinking_span("THINKING", {"gen_ai.usage.reasoning_tokens": 1_000_000})
    again = _thinking_span("THINKING", {"gen_ai.usage.reasoning_tokens": 1_000_000})
    keys = ("trace_id", "span_id", "start_time", "model_id", "usage_details", "cost_details")
    assert {k: first[k] for k in keys} == {k: again[k] for k in keys}


def test_an_agent_spans_usage_is_still_its_childrens():
    ev = _thinking_span("AGENT", {"gen_ai.usage.output_tokens": 500})
    assert ev["usage_details"] == {} and ev["model_id"] == ""
