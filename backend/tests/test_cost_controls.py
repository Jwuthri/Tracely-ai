"""Cost controls, budget event routing and notification checkpoints."""

from contextlib import nullcontext

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from tracely.auth.tokens import issue_session
from tracely.infrastructure.db.models import Incident, Monitor, MonitorStep, Project
from tracely.services import alert_events, budget_alerts, ingestion_service, monitoring_service


async def test_workspace_scoped_model_rates(client, make_workspace, session):
    project, owner, _ = await make_workspace("pricing", "tk_pricing", "owner@example.org")
    other, member, _ = await make_workspace("other", "tk_other", "member@example.org", "MEMBER")

    async def put(user, pid, rates, model="my-model"):
        headers = {"Authorization": f"Bearer {issue_session(user.id)}", "X-Expected-Project": pid}
        return await client.put("/api/trends/costs/price", headers=headers,
                                json={"model": model, "rates": rates})

    valid = {"input": 2.5, "output": 10}
    assert (await put(owner, other.id, valid)).status_code == 409
    assert (await put(member, other.id, valid)).status_code == 403
    for bad in (-1, 0, False, "3", 100001):
        assert (await put(owner, project.id, {**valid, "input": bad})).status_code == 422
    assert (await put(owner, project.id, valid, " ")).status_code == 422
    assert (await put(owner, project.id, valid)).json() == {"model_rates": {"my-model": valid}}
    await session.refresh(project)
    await session.refresh(other)
    assert project.model_rates == {"my-model": valid}
    assert other.model_rates is None
    assert (await put(owner, project.id, None)).json() == {"model_rates": {}}


def test_fallback_price_only_applies_to_unknown_models(monkeypatch):
    monkeypatch.setattr(ingestion_service, "resolve_rate", lambda m: (1, 2) if m == "known" else None)
    rates = dict.fromkeys(["private", "known"], {"input": 2.5, "output": 10})
    events = [dict(model_id=m, usage_details={"input": 1000, "output": 100}, cost_details={})
              for m in ("private", "known", "other", "private", "private")]
    events[3]["cost_details"] = {"reported": 0}
    events[4]["usage_details"] = {"input": 10**14}
    ingestion_service.IngestionService._attach_costs(events, rates)
    assert events[0]["cost_details"] == {"input": .0025, "output": .001}
    assert events[1]["cost_details"] == {"input": .001, "output": .0002}
    assert events[2]["cost_details"] == {}
    assert events[3]["cost_details"] == {"reported": 0}
    assert events[4]["cost_details"] == {}


def test_warning_collapses_simultaneous_thresholds():
    month = dict(application_usd=79, evaluation_usd=1, forecast_usd=110, budget_cents=10000,
                 unpriced=3)
    text, markers = budget_alerts.warning(month, set())
    assert markers == {"forecast", "80%"}
    assert "$110.00" in text and "Excludes 3" in text
    assert budget_alerts.warning(month, markers) is None
    text, markers = budget_alerts.warning({**month, "application_usd": 99}, markers)
    assert text.startswith("Budget reached") and "100%" in markers
    assert budget_alerts.warning(month, markers) is None


@pytest.mark.asyncio
async def test_hourly_budget_dedup_and_incident(monkeypatch):
    engine = create_engine("sqlite://")
    for table in (Project, Monitor, MonitorStep, Incident):
        table.__table__.create(engine)
    db = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(budget_alerts, "SyncSessionLocal", db)
    monkeypatch.setattr(monitoring_service, "SyncSessionLocal", db)
    monkeypatch.setattr(budget_alerts.provider, "use_project_key", lambda _: nullcontext())
    deliveries = []
    monkeypatch.setattr(monitoring_service, "dispatch_alert",
                        lambda channels, **kw: deliveries.append((channels, kw)))
    destinations = [{"type": "email", "to": "ops@example.org"},
                    {"type": "slack", "url": "https://hooks.slack.com/example"}]
    with db.begin() as s:
        for pid in ("on", "disabled", "no-limit"):
            s.add(Project(id=pid, slug=pid, name=pid,
                          monthly_budget_cents=10000 if pid != "no-limit" else None))
            s.add(Monitor(id=pid, project_id=pid, enabled=pid != "disabled", name="Spend",
                          channels=destinations, condition={"type": "budget_warning"},
                          min_interval_seconds=0))
    amount = 81

    async def usage(pid, since, month, now):
        assert pid == "on" and since == month and month.day == 1
        return [dict(calls=2, tokens=4, unpriced_calls=1, selected=True, monthly=True,
                     reported_usd=amount, estimated_usd=0, model="test", agent_id="a")], []
    monkeypatch.setattr(budget_alerts.spending, "usage", usage)
    assert await budget_alerts.check_budgets() == {"checked": 1, "errors": 0, "fired": 1}
    assert (await budget_alerts.check_budgets())["fired"] == 0
    amount = 102
    assert (await budget_alerts.check_budgets())["fired"] == 1
    assert (await budget_alerts.check_budgets())["fired"] == 0
    assert len(deliveries) == 2 and deliveries[0][0] == destinations
    assert "Budget reached" in deliveries[-1][1]["summary"]
    with db.begin() as s:
        row = s.scalars(select(Incident)).one()
        assert row.evidence == "/trends?view=costs" and row.project_id == "on"
        s.get(Project, "on").budget_notifications = {"period": "2021-02", "sent": ["100%"]}
        preview = alert_events.event_for_subject(s, "on", "budget_warning", "budget-preview")
        assert preview["summary"].startswith("Test") and preview["state"] == "test"
    assert (await budget_alerts.check_budgets())["fired"] == 1
