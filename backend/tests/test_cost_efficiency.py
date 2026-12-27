"""Cost per successful conversation uses eligible spend, including failed runs."""

from tracely.infrastructure.spans.efficiency import summarize


def _agent(slug, spend, success=1):
    return dict(agent=slug, conversations=3, eligible=2, successes=success,
                eligible_usd=spend, retry_calls=0, retry_unpriced=0,
                retry_usd=0, retry_trace="never-link")


def test_rank_by_unit_cost_and_weighted_total():
    result = summarize([_agent("slow", 5), _agent("large", 8, 2)], {"slow": "Slow"})
    assert result["per_success"] == 13 / 3
    assert result["agents"][0]["slug"] == "Slow"
    assert result["agents"][0]["retry_trace"] is None
    assert result["retries"] == []


def test_missing_success_or_unpriced_retry_never_looks_free():
    row = dict(_agent("a", 4, 0), retry_calls=1, retry_unpriced=1, retry_trace="t")
    result = summarize([row], {})
    assert result["per_success"] is None
    assert result["retry_usd"] is None
    assert result["retries"][0]["retry_trace"] == "t"
    assert summarize([], {})["per_success"] is None
    assert summarize([_agent("free", 0)], {})["per_success"] == 0


def test_show_five_expensive_examples_but_total_all_agents():
    rows = [dict(_agent(str(i), i), retry_calls=1, retry_usd=10-i) for i in range(10)]
    result = summarize(rows, {})
    assert result["retry_calls"] == 10 and result["conversations"] == 30
    assert [a["agent"] for a in result["agents"]] == list("98765")
    assert [a["agent"] for a in result["retries"]] == list("01234")
