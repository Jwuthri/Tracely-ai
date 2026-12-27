"""Agent incident transitions run real monitor rows and never send network requests."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from tracely.api.routers.monitors import _validate_condition, _validate_scope
from tracely.domain.alerting import build_context, catalog_for_trigger
from tracely.domain.monitoring.agent_health import spike
from tracely.infrastructure import spans
from tracely.infrastructure.db.models import Agent, Incident, Monitor, MonitorStep
from tracely.infrastructure.spans import monitor_metrics
from tracely.services import monitoring_service as ms

SPEC = dict(type="latency_spike", threshold=0.5, min_samples=10, window_minutes=30)
BASE = dict(count=10, latency_ms=100, cost_usd=1, priced=10, graded=10, failed=0)


@pytest.mark.parametrize(
    ("kind", "current", "expected"),
    [
        ("latency_spike", dict(latency_ms=151), True),
        ("latency_spike", dict(latency_ms=150), False),
        ("cost_spike", dict(cost_usd=1.51), True),
        ("cost_spike", dict(cost_usd=1.50), False),
        ("failure_spike", dict(failed=6), True),
        ("failure_spike", dict(failed=5), False),
    ],
)
def test_relative_changes_and_percentage_points(kind, current, expected):
    result = spike(dict(SPEC, type=kind), BASE | current, BASE, None)
    assert result.verdict.fires is expected
    assert not result.verdict.skipped_reason


@pytest.mark.parametrize(
    ("kind", "field", "value"),
    [
        ("latency_spike", "count", 9),
        ("cost_spike", "priced", 2),
        ("failure_spike", "graded", 1),
        ("latency_spike", "latency_ms", 0),
        ("cost_spike", "cost_usd", 0),
    ],
)
def test_insufficient_or_unusable_baseline(kind, field, value):
    res = spike(dict(SPEC, type=kind), BASE, BASE | {field: value}, None)
    assert not res.verdict.fires and res.verdict.skipped_reason


@pytest.mark.parametrize(
    "patch",
    [
        {"min_samples": 1},
        {"window_minutes": 4},
        {"window_minutes": 5.5},
        {"threshold": 0},
        {"threshold": "nan"},
        {"threshold": True},
        {"type": "failure_spike", "threshold": 1.1},
    ],
)
def test_invalid_rules(patch):
    with pytest.raises(HTTPException) as e:
        _validate_condition(SPEC | patch)
    assert e.value.status_code == 400


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    for model in (Agent, Incident, Monitor, MonitorStep):
        model.__table__.create(engine)
    with Session(engine, expire_on_commit=False) as s:
        s.add(Agent(id="a1", project_id="project", slug="writer"))
        s.add(Agent(id="a2", project_id="other", slug="editor"))
        s.commit()
        yield s
    engine.dispose()


def rule(session, condition):
    return ms.repo.monitor_create(
        session,
        "project",
        name="Health",
        description="",
        target_agent="writer",
        condition=condition,
        channels=[{"type": "slack"}],
        enabled=True,
        min_interval_seconds=86400,
    )


def test_scope_is_mandatory_and_project_local(session):
    _validate_condition(SPEC)
    _validate_scope(session, "project", SPEC, "writer")
    for target in ("", "editor"):
        with pytest.raises(HTTPException):
            _validate_scope(session, "project", SPEC, target)


async def test_legacy_channel_dedup_and_recovery(session, monkeypatch):
    m = rule(session, {"type": "agent_inactive", "window_minutes": 5})
    dispatch = Mock(return_value={"ok": 1})
    now = datetime.now(UTC)
    old = [{"created_at": (now - timedelta(hours=4)).replace(tzinfo=None), "trace_id": "abc"}]
    live = [{"created_at": now, "trace_id": "def"}]
    latest = AsyncMock(side_effect=[[], old, old, [], live, live])
    monkeypatch.setattr(ms.async_reader, "latest_ingestion", latest)
    monkeypatch.setattr(ms, "dispatch_alert", dispatch)
    states = [(await ms._evaluate_monitor(m, session))["transition"] for _ in range(6)]
    assert states == ["", "firing", "", "", "recovered", ""]
    latest.assert_called_with("project", ["a1"])
    assert dispatch.call_count == 2
    first, second = [call.kwargs for call in dispatch.call_args_list]
    assert first["view_url"].endswith("/traces/abc")
    assert second["webhook_payload"]["event"] == "monitor.recovered"
    assert second["view_url"].endswith("/traces/def")
    assert m.incident is None


async def test_flows_keep_original_baseline_across_ticks(session, monkeypatch):
    m = rule(session, SPEC)
    high = dict(BASE, latency_ms=180)
    low = dict(BASE, count=1)
    windows = AsyncMock(side_effect=[(high, BASE), (high, high), (low, high), (BASE, high)])
    monkeypatch.setattr(monitor_metrics, "windows", windows)
    monkeypatch.setattr(ms.repo, "advisory_score_names", lambda s, p: ["advisory"])
    monkeypatch.setattr(ms.alert_events, "project_name", lambda s, p: "Test")
    monkeypatch.setattr(ms, "has_flow", lambda m: True)
    run = Mock(return_value=SimpleNamespace(id="execution"))
    monkeypatch.setattr(ms, "run_flow", run)
    for expected in ["firing", "", "", "recovered"]:
        result = await ms._evaluate_monitor(m, session)
        assert result["transition"] == expected
        if expected != "recovered":
            assert m.incident["baseline"] == 100
        session.expire_all()
    assert m.incident is None and run.call_count == 2
    assert windows.call_args.args[:2] == ("project", "a1")
    assert windows.call_args.args[3:] == (30, ["advisory"])
    for call, state in zip(run.call_args_list, ("firing", "recovered"), strict=True):
        ctx = build_context(call.args[2])
        assert ctx["agent"]["slug"] == "writer"
        assert ctx["alert"]["state"] == state
        assert "/traces?agent=a1&from=" in ctx["alert"]["url"]
        assert ctx["metric"]["baseline"] == 100
        assert ctx["metric"]["sample_size"] == 10
    assert "alert.state" in {r["path"] for r in catalog_for_trigger("agent_inactive")}


def test_disarm_clears_incident_but_renaming_keeps_it(session):
    m = rule(session, SPEC)
    m.incident = {"baseline": 0}
    session.commit()
    ms.repo.monitor_update(session, "project", m.id, {"name": "New name"})
    assert m.incident
    ms.repo.monitor_update(session, "project", m.id, {"enabled": False})
    assert m.incident is None


async def test_clickhouse_needs_a_price_on_every_model_call(monkeypatch):
    async def query(sql, parameters):
        billable = "(arraySum(mapValues(usage_details)) > 0 OR model_id != '')"
        assert f"countIf({billable} AND empty(cost_details)) = 0" in " ".join(sql.split())
        return SimpleNamespace(column_names=["recent", "priced"], result_rows=[(1, 3)])

    client = AsyncMock(return_value=SimpleNamespace(query=query))
    monkeypatch.setattr(spans, "POSTGRES", False)
    monkeypatch.setattr(monitor_metrics.ch, "get_async_client", client)
    current, _ = await monitor_metrics.windows("project", "a1", datetime.now(UTC), 30, [])
    assert current == {"priced": 3}
