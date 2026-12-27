from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from tracely.api.routers import investigations as api
from tracely.auth.tokens import issue_session
from tracely.infrastructure import spans
from tracely.infrastructure.db.models import Agent, AgentVersion
from tracely.infrastructure.spans import investigations as db
from tracely.services.investigations import compare


def group(kind, owner, n, amount, recent=True, item=""):
    return dict(
        dimension=kind, owner_id=owner, n=n, amount=amount, recent=recent, item=item,
        example="new" if recent else "old",
    )


def test_rate_change_is_additive_under_mix_shift_and_traffic_growth():
    report = compare("failures", [
        group("total", "", 100, 20, False), group("total", "", 200, 30),
        group("agent", "a", 60, 20, False), group("agent", "a", 50, 0),
        group("agent", "b", 40, 0, False), group("agent", "c", 150, 30),
    ], {"a": "planner", "b": "writer", "c": "helper"}, {})
    assert report["delta"] == -5
    lead, _, new = report["groups"]["agent"]
    assert lead["name"] == "planner" and lead["effect"] == -20
    assert lead["example"] is None and lead["prior_example"] == "old"
    assert new["before"]["value"] is None and new["effect"] == 15
    assert sum(r["effect"] for r in report["groups"]["agent"]) == pytest.approx(-5)


def test_percentile_changes_are_within_cohort_and_require_both_windows():
    rows = [
        group("total", "", 100, 120, False), group("total", "", 210, 140),
        group("model", "", 100, 120, False, "m"), group("model", "", 200, 130, True, "m"),
        group("mixed", "", 10, 550),
    ]
    report = compare("p95", rows, {}, {})
    m, mixed = report["groups"]["model"]
    assert report["delta"] == 20 and m["effect"] == 10
    assert mixed["effect"] is None and mixed["name"] == "Multiple models"
    only_after = compare("tokens", [r for r in rows if r["recent"]], {}, {})
    assert only_after["delta"] is None and only_after["groups"]["model"][0]["effect"] is None
    assert compare("traces", [], {}, {})["groups"]["version"] == []


async def test_investigation_window_and_project_scope(
    client, make_workspace, session, engine, monkeypatch
):
    async with engine.begin() as c:
        await c.run_sync(Agent.__table__.create)
        await c.run_sync(AgentVersion.__table__.create)
    mine, user, _ = await make_workspace("one", "tk_a", "me@example.org")
    other, _, _ = await make_workspace("two", "tk_b", "other@example.org")
    session.add_all([
        Agent(id="a", slug="planner", project_id=mine.id),
        Agent(id="b", slug="hidden", project_id=other.id),
        AgentVersion(id="v1", agent_id="a", config_hash="v1.0"),
        AgentVersion(id="v2", agent_id="b", config_hash="hidden"),
    ])
    await session.commit()
    start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    end = start + timedelta(hours=7)

    async def advisory(pid):
        assert pid == mine.id
        return ["skip"]

    async def load(pid, frm, to, metric, excluded, offset):
        assert offset in (1, 7)
        assert (pid, frm, to, metric, excluded) == (mine.id, start, end, "failures", ["skip"])
        return [
            group("total", "", 10, 5), group("version", "a", 6, 4, item="v1"),
            group("version", "b", 4, 1, item="v2"),
        ]

    monkeypatch.setattr(api, "advisory_score_names", advisory)
    monkeypatch.setattr(db, "groups", load)

    async def fetch(project=mine.id, **params):
        return await client.get(
            "/api/trends/investigation",
            params={"start": start.isoformat(), "end": end.isoformat(), "metric": "failures", **params},
            headers={"Authorization": f"Bearer {issue_session(user.id)}", "X-Expected-Project": project},
        )

    assert (await fetch(other.id)).status_code == 409
    assert (await fetch(metric="unknown")).status_code == 422
    assert (await fetch(end=start.isoformat())).status_code == 422
    assert (await fetch(end=(start + timedelta(hours=25)).isoformat())).status_code == 422
    assert (await fetch(offset=0)).status_code == 422
    assert (await fetch(offset=91)).status_code == 422
    assert (await fetch(offset=7)).status_code == 200
    response = await fetch()
    assert response.status_code == 200 and "no-store" in response.headers["Cache-Control"]
    assert "hidden" not in response.text and "planner · v1.0" in response.text


async def test_clickhouse_filters_from_trace_start_and_skips_advisory(monkeypatch):
    start = datetime(2026, 4, 6, 13, tzinfo=UTC)
    end = start + timedelta(hours=5)

    async def query(sql, parameters):
        assert parameters["p"] == "mine" and parameters["adv"] == ["skip"]
        assert parameters["lo"] == parameters["start"] - 86_400_000
        assert parameters["hi"] == parameters["end"] - 86_400_000
        assert "min(start_time) >=" in sql and "min(start_time) <" in sql
        assert db.ch._FAILING in sql and "max(internal_kind)=''" in sql
        return SimpleNamespace(column_names=["n"], result_rows=[(10,)])

    async def client():
        return SimpleNamespace(query=query)

    monkeypatch.setattr(spans, "POSTGRES", False)
    monkeypatch.setattr(db.ch, "get_async_client", client)
    assert await db.groups("mine", start, end, "failures", ["skip"]) == [{"n": 10}]
