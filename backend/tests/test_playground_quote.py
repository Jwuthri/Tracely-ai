import pytest

from tracely.api.routers.audits import playground_quote
from tracely.infrastructure.llm import provider


def test_quote_separates_generation_and_trial_and_does_not_hide_unknown_prices(monkeypatch):
    monkeypatch.setattr(provider, "model_pricing", lambda m: (1, None) if m == "missing" else (1, 2))
    quote = playground_quote("target")
    assert quote["trial_usd"] == pytest.approx(0.0816)
    assert quote["draft_usd"] == pytest.approx(0.011)
    assert playground_quote("missing") == {"trial_usd": None, "draft_usd": quote["draft_usd"]}
