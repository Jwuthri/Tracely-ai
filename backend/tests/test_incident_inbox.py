"""Real DB rows and FastAPI role checks. No alert is ever sent over the network."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from tracely.api.auth import get_principal
from tracely.api.routers import incidents as api
from tracely.auth import Principal
from tracely.infrastructure.db import incidents, models, repositories as repo
from tracely.infrastructure.spans import async_reader
from tracely.services import monitoring_service as ms


@pytest.fixture
def db(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    for cls in (models.Project, models.User, models.OrgMembership, models.Monitor,
                models.MonitorStep, models.Incident):
        cls.__table__.create(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory() as s:
        for key in ("a", "b"):
            s.add(models.Project(id=key, organization_id=key, slug=key, name=key))
            s.add(models.User(id=key, display_name=key.upper(), email=key))
            s.add(models.OrgMembership(id=key, organization_id=key, user_id=key))
        s.add(models.User(id="x", is_active=False, email="disabled"))
        s.add(models.OrgMembership(id="x", organization_id="a", user_id="x"))
        s.add(models.Monitor(
            id="rule", project_id="a", name="Release", condition={"type": "gate_failed"},
            min_interval_seconds=0, channels=[{"type": "slack"}],
        ))
        s.commit()
    monkeypatch.setattr(api, "SyncSessionLocal", factory)
    monkeypatch.setattr(ms, "SyncSessionLocal", factory)
    monkeypatch.setattr(ms, "dispatch_alert", Mock(return_value={}))
    yield factory
    engine.dispose()


def _event(agent="writer", summary="Failed gate"):
    return ms.notify_event("a", dict(
        type="gate_failed", summary=summary, agent=agent, path="/gates/g",
    ))["fired"]


def _inbox(factory, view="open", project="a", now=None, compact=False):
    with factory() as s:
        return incidents.inbox(s, project, now or datetime.now(UTC), view, 0, 25, compact=compact)


def _act(factory, rid, action, value=""):
    with factory() as s:
        incidents.triage(s, "a", "a", rid, action, value, datetime.now(UTC))
        s.commit()


def test_group_ack_assign_snooze_and_resolve(db):
    assert _event() == 1
    result = _inbox(db)
    assert result["members"] == {"a": "A"}
    row, = result["items"]
    assert row["evidence"] == "/gates/g"
    assert row["agent"] == "writer" and row["severity"] == "high"
    rid = row["id"]
    assert _inbox(db, project="b")["items"] == []
    brief = _inbox(db, compact=True)
    assert brief["counts"]["open"] == 1 and not brief["members"]
    assert "timeline" not in brief["items"][0]
    _act(db, rid, "assign", "a")
    _act(db, rid, "severity", "low")
    _act(db, rid, "acknowledge")
    _act(db, rid, "acknowledge")
    assert _inbox(db, compact=True)["counts"]["open"] == 0
    _act(db, rid, "snooze", "1")
    assert _event(summary="Again") == 0
    # A different agent on the same rule is independent.
    assert _event("editor") == 1
    assert ms.dispatch_alert.call_count == 2
    quiet, = _inbox(db, "snoozed")["items"]
    assert quiet["observations"] == 2
    assert quiet["summary"] == "Again" and quiet["assignee"] == "a"
    assert quiet["severity"] == "low"
    assert [e["label"] for e in quiet["timeline"]] == [
        "Opened", "Assigned", "Severity changed to low", "Acknowledged", "Snoozed for 1h",
    ]
    assert _inbox(db, "acknowledged", now=datetime.now(UTC) + timedelta(hours=2))["items"][0]["id"] == rid
    _act(db, rid, "snooze", "0")
    assert _inbox(db, "acknowledged")["items"][0]["id"] == rid
    _act(db, rid, "resolve")
    assert _inbox(db, "resolved")["items"][0]["timeline"][-1]["label"] == "Resolved"
    with pytest.raises(ValueError, match="already resolved"):
        _act(db, rid, "assign", "a")
    assert _event() == 1
    assert len(_inbox(db)["items"]) == 2


def test_signed_in_only_and_workspace_guard(db):
    _event()
    rid = _inbox(db)["items"][0]["id"]
    app = FastAPI()
    app.include_router(api.router, prefix="/api")
    app.dependency_overrides[get_principal] = lambda: Principal("a", None, None, "ingest")
    with TestClient(app) as client:
        assert client.get("/api/incidents").status_code == 403

        def patch(project, action="acknowledge", value=""):
            return client.patch(
                "/api/incidents/" + rid,
                headers={"X-Expected-Project": project}, json=dict(action=action, value=value),
            )

        assert patch("a").status_code == 403
        app.dependency_overrides[get_principal] = lambda: Principal("b", "b", "OWNER", "local")
        assert patch("b").status_code == 404
        assert patch("a").status_code == 409
        app.dependency_overrides[get_principal] = lambda: Principal("a", "a", "MEMBER", "local")
        assert client.get("/api/incidents?limit=10000").status_code == 422
        assert client.get("/api/incidents").json()["counts"]["open"] == 1
        assert patch("a", "assign", "x").status_code == 409
        assert patch("a", "assign", "b").status_code == 409
        assert patch("a", "snooze", "-1").status_code == 409
        assert patch("a").status_code == 200
        assert client.get("/api/incidents?view=acknowledged").json()["items"][0]["id"] == rid


@pytest.mark.parametrize("change", ["disable", "delete", "edit"])
def test_changed_rule_closes_without_faking_recovery(db, change):
    _event()
    with db() as s:
        if change == "delete":
            repo.monitor_delete(s, "a", "rule")
        else:
            repo.monitor_update(s, "a", "rule",
                                {"enabled": False} if change == "disable" else {"target_agent": "x"})
    row, = _inbox(db, "resolved")["items"]
    assert row["timeline"][-1]["label"] in {"Rule disabled", "Rule deleted", "Rule changed"}


async def test_polled_incidents_ignore_test_and_missing_samples_then_recover(db, monkeypatch):
    with db() as s:
        repo.monitor_update(s, "a", "rule", {
            "condition": dict(type="score_below", threshold=0.5, score_name="quality"),
        })
    low, high = [{"verdict": "FAIL", "value": .1}], [{"verdict": "PASS", "value": .8}]
    monkeypatch.setattr(
        async_reader, "score_samples_in_window", AsyncMock(side_effect=[low, low, [], low, high]),
    )
    monitor = ms.MonitoringService()
    await monitor.evaluate_one("a", "rule")
    assert _inbox(db)["items"] == []
    assert (await monitor.evaluate_all())["fired"] == 1
    row, = _inbox(db)["items"]
    with pytest.raises(ValueError):
        _act(db, row["id"], "resolve")
    _act(db, row["id"], "snooze", "24")
    for _ in range(2):
        assert (await monitor.evaluate_all())["fired"] == 0
        assert len(_inbox(db, "snoozed")["items"]) == 1
    assert (await monitor.evaluate_all())["fired"] == 0
    with db() as s:
        saved = s.scalar(select(models.Incident))
        assert saved.timeline[-1]["label"] == "Recovered"
        assert saved.resolved_at and not saved.snoozed_until


async def test_a_judge_outage_does_not_recover_a_fail_rate_incident(db, monkeypatch):
    with db() as s:
        repo.monitor_update(s, "a", "rule", {
            "condition": dict(
                type="fail_rate_over", threshold=.3, score_name="quality", min_samples=5,
            ),
        })
    failing = [{"verdict": "FAIL", "value": 0.0}] * 5
    outage = [{"verdict": "ERROR", "value": None}] * 5
    monkeypatch.setattr(
        async_reader, "score_samples_in_window", AsyncMock(side_effect=[failing, outage]),
    )
    monitor = ms.MonitoringService()
    assert (await monitor.evaluate_all())["fired"] == 1
    assert (await monitor.evaluate_all())["fired"] == 0
    assert len(_inbox(db)["items"]) == 1
