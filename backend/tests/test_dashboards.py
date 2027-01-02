"""Dashboards over HTTP: who may read and change them, and what the query endpoint returns."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
import pytest_asyncio

from tracely.auth.tokens import issue_session
from tracely.domain.metrics import STARTER
from tracely.infrastructure.db.dashboards import Dashboard
from tracely.infrastructure.db.models import Agent, AgentVersion, OrgMembership
from tracely.services import metrics_service

CHART = {"title": "Traces", "type": "line", "query": {"measure": "traces", "bucket": "day"}}


@pytest_asyncio.fixture(autouse=True)
async def tables(engine):
    async with engine.begin() as conn:
        for model in (Dashboard, Agent, AgentVersion):
            await conn.run_sync(model.__table__.create)


@pytest.fixture
def people(make_workspace, session):
    async def make():
        project, owner, _ = await make_workspace("ws", "tk_ws", "owner@x.test")
        _, member, _ = await make_workspace("own", "tk_own", "member@x.test")
        session.add(OrgMembership(id="m2", user_id=member.id, organization_id=project.organization_id, role="MEMBER"))
        await session.commit()
        return project, *({"Authorization": f"Bearer {issue_session(u.id)}", "X-Tracely-Project": project.id}
                          for u in (owner, member))
    return make


async def test_a_workspace_starts_with_a_dashboard_and_shares_its_own(client, people):
    project, owner, member = await people()
    key = {"Authorization": "Bearer tk_ws"}
    first = (await client.get("/api/dashboards", headers=key)).json()
    assert [d["id"] for d in first["dashboards"]] == ["starter"]
    assert first["can_edit"] is False and len(first["dashboards"][0]["config"]["charts"]) == len(STARTER.charts)

    made = await client.post("/api/dashboards", headers=member, json={"name": " Ours ", "config": {"charts": [CHART]}})
    assert made.status_code == 201, made.text
    made = made.json()
    assert made["name"] == "Ours" and made["can_delete"] and made["config"]["charts"][0]["id"]
    seen = (await client.get("/api/dashboards", headers=owner)).json()
    assert seen["can_edit"] and seen["dashboards"][1]["id"] == made["id"]

    change = {"name": "Renamed", "config": {"days": 30, "charts": []}, "revision": 1}
    saved = await client.put(f"/api/dashboards/{made['id']}", headers=owner, json=change)
    assert saved.json()["revision"] == 2
    stale = await client.put(f"/api/dashboards/{made['id']}", headers=member, json=change)
    assert stale.status_code == 409
    wrong = await client.put(f"/api/dashboards/{made['id']}", json=change | {"revision": 2},
                             headers=owner | {"X-Expected-Project": "elsewhere"})
    assert wrong.status_code == 409

    # Only the author or an admin deletes. Another workspace cannot even find it.
    theirs = (await client.post("/api/dashboards", headers=owner, json={"name": "O", "config": {}})).json()
    assert (await client.delete(f"/api/dashboards/{theirs['id']}", headers=member)).status_code == 403
    outside = {"Authorization": member["Authorization"]}
    mine = (await client.get("/api/dashboards", headers={"Authorization": "Bearer tk_own"})).json()
    assert [d["id"] for d in mine["dashboards"]] == ["starter"]
    other = outside | {"X-Tracely-Project": mine["project_id"]}
    for method, body in (("PUT", change), ("DELETE", None)):
        r = await client.request(method, f"/api/dashboards/{theirs['id']}", headers=other, json=body)
        assert r.status_code == 404
    assert (await client.delete(f"/api/dashboards/{theirs['id']}", headers=owner)).status_code == 200


@pytest.mark.parametrize("config", [
    {"charts": [CHART | {"type": "pie"}]},
    {"charts": [CHART | {"query": {"measure": "traces"}}]},
    {"charts": [CHART | {"type": "number"}]},
    {"charts": [CHART | {"type": "table"}]},
    {"charts": [CHART | {"type": "bar", "query": {"measure": "failure_rate", "bucket": "day", "group_by": [{"dimension": "agent"}]}}]},
    {"charts": [CHART | {"type": "bar", "query": {"measure": "traces", "bucket": "day", "group_by": [{"dimension": "model"}]}}]},
    {"charts": [CHART | {"id": "a"}] * 2},
    {"charts": [CHART] * 25},
    {"filters": [{"dimension": "evaluator", "values": ["x"]}]},
    {"days": 365},
    {"charts": [CHART | {"query": {"measure": "traces", "bucket": "day", "sql": "1"}}]},
])
async def test_a_chart_that_could_not_be_drawn_is_refused(client, people, config):
    _, owner, _ = await people()
    r = await client.post("/api/dashboards", headers=owner, json={"name": "d", "config": config})
    assert r.status_code == 422, r.text


async def test_the_query_endpoint_names_groups_and_fills_quiet_buckets(client, people, session, monkeypatch):
    project, *_ = await people()
    session.add_all([Agent(id="a1", project_id=project.id, slug="planner"),
                     Agent(id="x1", project_id="elsewhere", slug="secret"),
                     AgentVersion(id="ver", agent_id="a1", config_hash="v3")])
    await session.commit()
    asked = {}

    async def advisory(_):
        return ["advice"]

    async def store(pid, q, window, bucket, advisory):
        asked.update(project=pid, filters=[f.values for f in q.filters], bucket=bucket, advisory=advisory)
        cell = {"value": 0.5, "samples": 4}
        return {"total": cell, "groups": 3, "series": [
            {"group": ("a1",), "other": False, **cell, "points": {datetime(2026, 5, 2, tzinfo=UTC): cell}},
            {"group": ("other",), "other": True, **cell, "points": {}}]}

    monkeypatch.setattr(metrics_service, "advisory_score_names", advisory)
    monkeypatch.setattr(metrics_service.metrics, "query", store)
    body = {"measure": "failure_rate", "bucket": "auto", "group_by": [{"dimension": "agent"}], "limit": 1,
            "filters": [{"dimension": "agent", "values": ["planner", "secret"]}, {"dimension": "version", "values": ["v3"]}],
            "start": "2026-05-01T06:00:00Z", "end": "2026-05-04T00:00:00Z"}
    r = await client.post("/api/metrics/query", headers={"Authorization": "Bearer tk_ws"}, json=body)
    assert r.status_code == 200, r.text
    data = r.json()
    assert asked == {"project": project.id, "bucket": "day", "advisory": ["advice"],
                     "filters": [["planner", "secret", "a1"], ["v3", "ver"]]}
    assert data["groups"] == {"total": 3, "shown": 1, "in_other": 2}
    assert data["series"][0]["group"] == [{"dimension": "agent", "value": "a1", "label": "planner"}]
    assert [p["value"] for p in data["series"][0]["points"]] == [None, 0.5, None]
    assert [b["partial"] for b in data["buckets"]] == [True, False, False]

    async def slow(*_):
        raise metrics_service.metrics.MetricsTooSlow

    monkeypatch.setattr(metrics_service.metrics, "query", slow)
    r = await client.post("/api/metrics/query", headers={"Authorization": "Bearer tk_ws"}, json=body)
    assert r.status_code == 504 and "shorter range" in r.json()["detail"]
    for bad in ({"days": 91}, {"start": "2026-01-01T00:00:00Z", "end": "2026-05-04T00:00:00Z"},
                {"start": "2026-05-01T00:00:00Z", "end": None}, {"bucket": "hour", "start": "2026-04-01T00:00:00Z"}):
        r = await client.post("/api/metrics/query", headers={"Authorization": "Bearer tk_ws"}, json=body | bad)
        assert r.status_code == 422, bad
    assert (await client.post("/api/metrics/query", json=body)).status_code == 401
