"""Per-evaluator LLM-judge cost math — pure tests, no LLM, no DB.

Locks down the (model_id × tokens → USD cents) pricing pipeline that backs `/api/evaluators/cost`
and the Trends cost view. The actual OpenRouter `/models` fetch is mocked so tests stay offline.
"""

from __future__ import annotations

import pytest
from pytest import approx

from tracely.infrastructure.llm import provider


# ── _per_mtok: OpenRouter publishes $/token strings; we store $/Mtok ──────────
def test_per_mtok_converts_dollars_per_token():
    # Float arithmetic drift on 1e-N * 1e6 → approx, not strict equality.
    assert provider._per_mtok("0.0000005") == approx(0.5)     # $0.50 / Mtok
    assert provider._per_mtok("0.000003") == approx(3.0)
    assert provider._per_mtok("1e-7") == approx(0.1)


def test_per_mtok_handles_missing_and_zero():
    # Missing / variable prices stay distinct from "$0.00/Mtok" so the UI can show "—".
    assert provider._per_mtok(None) is None
    assert provider._per_mtok("") is None
    assert provider._per_mtok("not-a-number") is None
    assert provider._per_mtok("-1") is None      # OpenRouter's "variable price" (openrouter/auto)
    assert provider._per_mtok("nan") is None
    # A free model is priced: at nothing. Reading it as unknown made audits refuse it.
    assert provider._per_mtok("0") == 0.0
    assert provider._per_mtok("0.0") == 0.0


def serve_catalog(monkeypatch: pytest.MonkeyPatch, pricing: dict[str, dict[str, str]]) -> None:
    """Serve `{model_id: OpenRouter pricing strings}` as the live catalog, read on the next lookup
    through the same parsing as a real `/models` response."""
    import httpx

    body = {"data": [{"id": mid, "name": mid, "pricing": p} for mid, p in pricing.items()]}

    class _Resp:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict[str, object]:
            return body

    monkeypatch.setattr(httpx, "get", lambda *a, **kw: _Resp())
    monkeypatch.setattr(provider, "_models_cache", {"ts": 0.0, "by_id": None})


# `(pricing strings, priced)`: a model is priced only when both of its sides are known, because
# `estimate_cost_usd` bills an unknown side at $0 and a USD budget would never see that spend.
PRICE_CASES = [
    pytest.param({"prompt": "0", "completion": "-1"}, False, id="free-in-variable-out"),
    pytest.param({"prompt": "-1", "completion": "0"}, False, id="variable-in-free-out"),
    pytest.param({"prompt": "0.000001"}, False, id="priced-in-missing-out"),
    pytest.param({"prompt": "0", "completion": "0"}, True, id="free"),
    pytest.param({"prompt": "-1", "completion": "-1"}, False, id="variable"),
]


def test_a_free_model_in_the_live_catalog_is_priced_at_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The live entry shadows the static fallback, so a free model read as `(None, None)` there
    and `start_run`'s unpriced check refused it."""
    free = "inclusionai/ling-3.0-flash:free"
    serve_catalog(monkeypatch, {free: {"prompt": "0", "completion": "0"}})
    assert provider.model_pricing(free) == (0.0, 0.0)
    assert provider.estimate_cost_usd(free, 1000, 1000) == 0.0


@pytest.mark.parametrize("pricing,priced", PRICE_CASES)
def test_a_model_is_priced_only_when_both_sides_are_known(
    monkeypatch: pytest.MonkeyPatch, pricing: dict[str, str], priced: bool
) -> None:
    serve_catalog(monkeypatch, {"vendor/model": pricing})
    assert provider.has_known_price("vendor/model") is priced


def test_a_model_no_catalog_lists_has_no_known_price(monkeypatch: pytest.MonkeyPatch) -> None:
    serve_catalog(monkeypatch, {})
    assert provider.has_known_price("vendor/imaginary-model-9000") is False
    assert provider.has_known_price("openai/gpt-5.4-nano") is True  # the static fallback


# ── model_pricing: live → fallback → unknown ─────────────────────────────────
def test_model_pricing_prefers_live_openrouter(monkeypatch):
    monkeypatch.setattr(
        provider,
        "_openrouter_models",
        lambda: {
            "openai/gpt-5.4-nano": {
                "name": "GPT-5.4 Nano",
                "prompt_per_mtok": 0.05,        # overrides the static $0.10
                "completion_per_mtok": 0.20,
            }
        },
    )
    pin, pout = provider.model_pricing("openai/gpt-5.4-nano")
    assert (pin, pout) == (0.05, 0.20)


def test_model_pricing_falls_back_to_static_table_when_offline(monkeypatch):
    monkeypatch.setattr(provider, "_openrouter_models", lambda: {})
    # Asserts the *behavior* (offline → consult the static table), not a literal price: the table
    # is refreshed from OpenRouter whenever the catalog moves, and that must not break this test.
    expected = provider._FALLBACK_PRICING_USD_PER_MTOK["openai/gpt-5.4-nano"]
    assert provider.model_pricing("openai/gpt-5.4-nano") == expected


def test_model_pricing_unknown_returns_none(monkeypatch):
    monkeypatch.setattr(provider, "_openrouter_models", lambda: {})
    assert provider.model_pricing("vendor/imaginary-model-9000") == (None, None)


def test_model_pricing_normalizes_bare_id_to_openai_prefix(monkeypatch):
    monkeypatch.setattr(provider, "_openrouter_models", lambda: {})
    # `gpt-5.4-nano` (bare) is the OpenAI direct-endpoint form — normalize to `openai/gpt-5.4-nano`.
    expected = provider._FALLBACK_PRICING_USD_PER_MTOK["openai/gpt-5.4-nano"]
    assert provider.model_pricing("gpt-5.4-nano") == expected


def test_model_pricing_empty_id_is_unknown(monkeypatch):
    monkeypatch.setattr(provider, "_openrouter_models", lambda: {})
    assert provider.model_pricing("") == (None, None)
    assert provider.model_pricing(None) == (None, None)  # type: ignore[arg-type]


# ── estimate_cost_usd_cents: the math ────────────────────────────────────────
def test_estimate_cost_unknown_model_is_zero_not_error(monkeypatch):
    monkeypatch.setattr(provider, "_openrouter_models", lambda: {})
    # Unknown model → 0 cents (not an exception). UI is responsible for distinguishing
    # "no price available" from "really $0" — keep this side numeric.
    assert provider.estimate_cost_usd_cents("vendor/unknown", 1_000_000, 1_000_000) == 0


def _priced(monkeypatch, prompt_per_mtok: float, completion_per_mtok: float) -> str:
    """Pin a synthetic model at an exact price so the arithmetic below is locked independently of
    whatever the real catalog charges this month."""
    monkeypatch.setattr(
        provider, "_openrouter_models",
        lambda: {"test/judge": {"name": "T", "prompt_per_mtok": prompt_per_mtok,
                                "completion_per_mtok": completion_per_mtok}},
    )
    return "test/judge"


def test_estimate_cost_for_known_model_rounds_to_cents(monkeypatch):
    mid = _priced(monkeypatch, 0.10, 0.40)
    # 1M input + 1M output = $0.10 + $0.40 = $0.50 = 50¢
    assert provider.estimate_cost_usd_cents(mid, 1_000_000, 1_000_000) == 50


def test_estimate_cost_sub_cent_call_floors_to_zero(monkeypatch):
    mid = _priced(monkeypatch, 0.10, 0.40)
    # 543 in + 73 out: (543*0.10 + 73*0.40)/1M $ ≈ $0.0000835 → 0¢
    assert provider.estimate_cost_usd_cents(mid, 543, 73) == 0


def test_estimate_cost_uses_bankers_rounding_on_exact_half_cent(monkeypatch):
    mid = _priced(monkeypatch, 15.0, 75.0)
    # 50k in + 5k out → (50000*15 + 5000*75)/1M $ = $1.125 → exactly 112.5¢.
    # Python's `round` uses banker's rounding: 112.5 → 112, not 113. Documented here so nobody
    # "fixes" it back to 113.
    assert provider.estimate_cost_usd_cents(mid, 50_000, 5_000) == 112


def test_estimate_cost_zero_tokens_is_zero(monkeypatch):
    monkeypatch.setattr(provider, "_openrouter_models", lambda: {})
    assert provider.estimate_cost_usd_cents("openai/gpt-5.4-nano", 0, 0) == 0


def test_estimate_cost_handles_half_priced_models(monkeypatch):
    # Model with prompt price but no completion price → only the prompt half is billed.
    monkeypatch.setattr(
        provider,
        "_openrouter_models",
        lambda: {"vendor/half": {"name": "Half", "prompt_per_mtok": 10.0, "completion_per_mtok": None}},
    )
    # 1M input * $10 = $10 = 1000¢; output contributes 0
    assert provider.estimate_cost_usd_cents("vendor/half", 1_000_000, 5_000_000) == 1_000


# ── /api/evaluators/cost: one evaluator, several models ──────────────────────
class _FakeClickHouse:
    """Answers the cost query with `rows`, as `(name, model, input tokens, output tokens)`."""

    def __init__(self, rows):
        self.sql = ""
        self.column_names = (
            "name",
            "model",
            "runs",
            "input_tokens",
            "output_tokens",
            "total_tokens",
        )
        self.result_rows = [(name, mid, 1, i, o, i + o) for name, mid, i, o in rows]

    async def query(self, sql, parameters=None):
        self.sql = sql
        return self


async def _evaluator_cost(monkeypatch, rows) -> tuple[dict, str]:
    """The route's answer over the ClickHouse reader, and the SQL the reader sent."""
    from tracely.api.routers import evaluators as router
    from tracely.infrastructure.clickhouse import async_reader as ch_reads

    fake = _FakeClickHouse(rows)

    async def client():
        return fake

    async def traces(project_id, days):
        return 1000

    monkeypatch.setattr(ch_reads, "get_async_client", client)
    monkeypatch.setattr(ch_reads, "traces_in_window", traces)
    monkeypatch.setattr(router, "async_reader", ch_reads)
    monkeypatch.setattr(provider, "_encrypted_key_for", lambda pid: None)
    monkeypatch.setattr(
        provider,
        "_openrouter_models",
        lambda: {
            "test/big": {"name": "B", "prompt_per_mtok": 4.0, "completion_per_mtok": 20.0},
            "test/small": {"name": "S", "prompt_per_mtok": 0.10, "completion_per_mtok": 0.50},
            "test/round": {"name": "R", "prompt_per_mtok": 15.0, "completion_per_mtok": 75.0},
        },
    )
    return await router.evaluator_cost(days=30, project_id="p"), fake.sql


async def test_each_models_tokens_are_priced_at_that_models_price(monkeypatch):
    out, sql = await _evaluator_cost(
        monkeypatch,
        [
            ("judge", "test/small", 10_000_000, 1_000_000),  # $1.00 + $0.50 = $1.50
            ("other", "test/small", 1_000_000, 0),  # $0.10
            ("judge", "test/big", 500_000, 50_000),  # $2.00 + $1.00 = $3.00, the latest model
        ],
    )
    # a row without usage is no run, and must not become the evaluator's latest model
    assert "GROUP BY name, model HAVING runs > 0 ORDER BY max(created_at)" in sql
    assert out == {
        "evaluators": {
            "judge": {
                "runs": 2,
                "input_tokens": 10_500_000,
                "output_tokens": 1_050_000,
                "total_tokens": 11_550_000,
                "cost_usd_cents": 450,
                "model": "test/big",
                "models": ["test/small", "test/big"],
            },
            "other": {
                "runs": 1,
                "input_tokens": 1_000_000,
                "output_tokens": 0,
                "total_tokens": 1_000_000,
                "cost_usd_cents": 10,
                "model": "test/small",
            },
        },
        "summary": {
            "days": 30,
            "traces_in_window": 1000,
            "total_runs": 3,
            "total_input_tokens": 11_500_000,
            "total_output_tokens": 1_050_000,
            "total_cost_usd_cents": 460,
        },
    }


@pytest.mark.parametrize(
    "rows,cents",
    [
        # 0.4¢ + 0.4¢ = 0.8¢ → 1¢; rounding each model on its own would give 0¢
        ([("test/big", 1_000, 0), ("test/small", 40_000, 0)], 1),
        # a model with no known price adds 0, as it does alone; the priced one keeps its $3.00
        ([("vendor/unknown", 10_000_000, 1_000_000), ("test/big", 500_000, 50_000)], 300),
        # one model: exactly `estimate_cost_usd_cents`, its half-cent rounding included (112.5 → 112)
        ([("test/round", 50_000, 5_000)], 112),
    ],
    ids=["rounded-once", "unknown-price", "one-model"],
)
async def test_evaluator_cost_edges(monkeypatch, rows, cents):
    out, _ = await _evaluator_cost(monkeypatch, [("judge", *r) for r in rows])
    assert out["evaluators"]["judge"]["cost_usd_cents"] == cents
    assert out["summary"]["total_cost_usd_cents"] == cents


# ── _openrouter_models: parses the catalog response shape ────────────────────
def test_openrouter_models_parses_pricing_from_catalog(monkeypatch):
    class _Resp:
        def raise_for_status(self): pass
        def json(self):
            return {"data": [
                {"id": "openai/gpt-5.4-nano", "name": "GPT-5.4 Nano",
                 "pricing": {"prompt": "0.0000001", "completion": "0.0000004"}},
                {"id": "free/model", "name": "Free",
                 "pricing": {"prompt": "0", "completion": "0"}},  # free → 0.0, priced
                {"id": "weird/missing-pricing", "name": "No pricing"},
            ]}

    class _Httpx:
        def get(self, *a, **kw): return _Resp()

    import sys
    import types

    fake_httpx = types.ModuleType("httpx")
    fake_httpx.get = _Httpx().get  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "httpx", fake_httpx)
    monkeypatch.setattr(provider.settings, "openrouter_api_key", "test-key")
    provider._models_cache["by_id"] = None  # force refresh
    provider._models_cache["ts"] = 0.0

    out = provider._openrouter_models()
    assert out["openai/gpt-5.4-nano"]["prompt_per_mtok"] == approx(0.1)
    assert out["openai/gpt-5.4-nano"]["completion_per_mtok"] == approx(0.4)
    assert out["free/model"]["prompt_per_mtok"] == 0.0        # free is priced, at nothing
    assert out["weird/missing-pricing"]["prompt_per_mtok"] is None

    # Back-compat shim still returns name-only.
    names = provider._openrouter_model_names()
    assert names["openai/gpt-5.4-nano"] == "GPT-5.4 Nano"


@pytest.mark.parametrize("stale", [None, {"x/y": {"name": "y"}}], ids=["cold", "stale-copy"])
def test_a_failed_catalog_fetch_is_retried_after_a_cooldown(monkeypatch, stale):
    """The 60 s cooldown after a failed fetch used to need a stale copy: with OpenRouter
    unreachable since boot, every `resolve_rate` (one per ingested span batch) waited out its own
    10 s timeout."""
    import sys
    import types

    calls = []

    def unreachable(*a, **kw):
        calls.append(1)
        raise RuntimeError("timed out")

    fake_httpx = types.ModuleType("httpx")
    fake_httpx.get = unreachable  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "httpx", fake_httpx)
    clock = [1000.0]
    monkeypatch.setattr(provider, "time", types.SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(provider, "_models_cache", {"ts": clock[0] - 2 * provider._MODELS_TTL_S, "by_id": stale})

    for _ in range(5):
        assert provider._openrouter_models() == (stale or {})
    assert len(calls) == 1
    clock[0] += 61
    provider._openrouter_models()
    assert len(calls) == 2


# ── the curated dropdown vs the pricing table ────────────────────────────────
def test_every_curated_model_has_a_fallback_price():
    """Adding a model to the dropdown without a fallback price is silent: the column works, but
    with OpenRouter unreachable its cost renders $0.00 and quietly under-reports judge spend."""
    missing = [mid for mid, _ in provider._CURATED_MODELS
               if mid not in provider._FALLBACK_PRICING_USD_PER_MTOK]
    assert missing == [], f"curated models with no fallback price: {missing}"


def test_config_default_models_are_priced():
    """The judge / meta-analysis / rolling-summary defaults never appear in the dropdown, but they
    DO get stamped onto scores — so they need prices too, or their spend reads as free."""
    from tracely.config import settings

    defaults = {settings.llm_judge_model, settings.meta_analysis_model,
                settings.rolling_summary_model}
    missing = [m for m in defaults
               if provider._normalize_model(m) not in provider._FALLBACK_PRICING_USD_PER_MTOK]
    assert missing == [], f"config default models with no fallback price: {missing}"


def test_curated_models_have_no_duplicates():
    ids = [mid for mid, _ in provider._CURATED_MODELS]
    assert len(ids) == len(set(ids))


def test_built_in_list_is_the_four_big_providers_only():
    """Every other vendor's model is one a workspace adds itself (`project_models`)."""
    vendors = {mid.split("/")[0] for mid, _ in provider._CURATED_MODELS}
    assert vendors == {"anthropic", "openai", "google", "x-ai"}


def test_every_text_default_is_a_built_in_model():
    """A default the pickers can't show reads as "not in the model list" on a fresh workspace."""
    from tracely.config import settings

    built_in = {mid for mid, _ in provider._CURATED_MODELS}
    defaults = {settings.llm_judge_model, settings.meta_analysis_model, settings.rolling_summary_model,
                settings.agent_model, settings.assistant_model, settings.assistant_tool_selector_model}
    assert {provider._normalize_model(m) for m in defaults} <= built_in
