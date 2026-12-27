"""Cost diagnostics never assign hypothetical savings to absent data."""

from datetime import UTC, datetime

from tracely.services.spending import summary


def row(**kwargs):
    return dict({
        "agent_id": "a", "model": "m", "calls": 4, "tokens": 1600,
        "reported_usd": 2, "estimated_usd": 3, "selected": True, "monthly": False,
        "unpriced_calls": 2, "missing_tokens": 1,
        "split_input": 250, "split_output": 150, "split_usd": 2, "split_calls": 1,
    }, **kwargs)


def test_pricing_gaps_and_cost_basis_match_the_selected_window():
    rows = [
        row(), row(agent_id="b", split_usd=0),
        row(model="", missing_tokens=0, split_calls=0),
        row(selected=False, monthly=True, split_usd=10),
    ]
    report = summary(datetime(2026, 3, 10, tzinfo=UTC), {"a": "alpha", "b": "beta"}, rows, [], None)
    assert report["gaps"] == {"missing_model": 2, "missing_tokens": 2, "missing_price": 2}
    assert sum(report["gaps"].values()) == report["application"]["unpriced_calls"]
    assert report["models"][0]["comparable"] == dict(input=500, output=300, usd=2, calls=2)
    assert report["agents"][0]["comparable"] == dict(input=250, output=150, usd=2, calls=1)
    assert report["agents"][1]["comparable"]["usd"] == 0
    assert "comparable" not in report["models"][1]
    assert report["month"]["application_usd"] == 5
    assert report["application"]["reported_usd"] == 6


def test_no_repricing_basis_when_all_spans_lack_a_price_or_split():
    report = summary(datetime(2026, 3, 10, tzinfo=UTC), {}, [row(split_calls=0)], [], None)
    assert "comparable" not in report["agents"][0]
    assert "comparable" not in report["models"][0]
