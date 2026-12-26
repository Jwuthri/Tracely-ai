from datetime import UTC, datetime

import pytest
from opentelemetry.proto.trace.v1.trace_pb2 import Span

from tracely.auth.tokens import issue_session
from tracely.infrastructure.llm import provider
from tracely.otel.span_mapper import _map_span
from tracely.services.spending import summary

PATH = "/api/trends/costs"


@pytest.mark.parametrize(
    "amount, expected",
    [
        ("0.125", {"reported": 0.125}),
        ("0", {"reported": 0}),
        ("-1", {}),
        ("inf", {}),
        ("NaN", {}),
        ("1000000", {}),
    ],
)
def test_only_span_level_generation_price_is_reported(amount, expected):
    span = Span(trace_id=b"a" * 16, span_id=b"b" * 8)
    span.attributes.add(key="tracely.observation.type").value.string_value = "GENERATION"
    resource = {"tracely.cost_usd": "99"}
    assert _map_span(resource, "", "", span, "p")["cost_details"] == {}
    span.attributes.add(key="llm.cost.total").value.string_value = amount
    assert _map_span(resource, "", "", span, "p")["cost_details"] == expected
    span.attributes[0].value.string_value = "AGENT"
    assert _map_span(resource, "", "", span, "p")["cost_details"] == {}


def test_budget_uses_calendar_month_and_preserves_price_gaps(monkeypatch):
    monkeypatch.setattr(
        provider, "model_pricing", lambda m: (2, 4) if m == "judge" else (None, None)
    )
    calls = dict(
        agent_id="a",
        model="m",
        calls=3,
        tokens=150,
        reported_usd=2,
        estimated_usd=3,
        unpriced_calls=1,
        selected=True,
        monthly=False,
    )
    judge = dict(
        model="judge", runs=1, input_tokens=1_000_000, output_tokens=0, selected=True, monthly=True
    )
    app = [calls, {**calls, "selected": False, "monthly": True, "reported_usd": 5}]
    judges = [judge, {**judge, "model": "unpriced"}]
    date = datetime(2024, 2, 11, tzinfo=UTC)
    report = summary(date, {"a": "orders"}, app, judges, 3400)
    assert report["application"]["reported_usd"] == 2
    assert report["agents"] == [dict(report["application"], agent_id="a", slug="orders")]
    assert report["models"] == [dict(report["application"], model="m")]
    assert report["evaluation"] == dict(estimated_usd=2, unpriced_runs=1)
    assert report["month"] == dict(
        application_usd=8, evaluation_usd=2, forecast_usd=29, unpriced=2, budget_cents=3400
    )
    assert summary(date.replace(day=1), {}, app, judges, None)["month"]["forecast_usd"] is None
    assert summary(date, {}, [], [], None)["month"]["forecast_usd"] is None


async def test_only_admins_set_budget_for_expected_project(client, make_workspace, session):
    project, owner, _ = await make_workspace("owner", "tk_one", "owner@example.org")
    other, member, _ = await make_workspace("member", "tk_two", "member@example.org", "MEMBER")

    async def put(user, pid, cents):
        headers = {"Authorization": f"Bearer {issue_session(user.id)}", "X-Expected-Project": pid}
        return await client.put(PATH + "/budget", headers=headers, json={"budget_cents": cents})

    assert (await put(owner, other.id, 5)).status_code == 409
    assert (await put(member, other.id, 5)).status_code == 403
    for v in [False, -1, 0, "1", 1.5, 1_000_000_001]:
        assert (await put(owner, project.id, v)).status_code == 422
    assert (await put(owner, project.id, 5000)).json() == {"budget_cents": 5000}
    await session.refresh(project)
    await session.refresh(other)
    assert project.monthly_budget_cents == 5000 and other.monthly_budget_cents is None
    assert (await put(owner, project.id, None)).status_code == 200
    await session.refresh(project)
    assert project.monthly_budget_cents is None
