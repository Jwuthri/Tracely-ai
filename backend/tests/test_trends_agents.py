"""Project isolation and parity for Trends agent and version reads."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from tracely.api.routers import analytics
from tracely.infrastructure.clickhouse import async_reader as ch
from tracely.infrastructure.db.models import Agent, AgentVersion
from tracely.infrastructure.spans import reads as pg


async def test_agent_metrics_scope_and_verdict(monkeypatch):
    sample = dict(agent_id="a", traces=10, failures=2, errors=1, p50=10, p95=99, tokens=3)

    async def query(sql, parameters):
        assert parameters == {"p": "mine", "d": 14, "adv": ["advice"]}
        assert sql.count("project_id = {p:String}") == 3
        assert ch._REAL in sql and ch._TRACE_AGENT in sql
        assert ch._ONLINE in sql and "name NOT IN {adv:Array(String)}" in sql
        assert "min(start_time) >= subtractDays" in sql
        return SimpleNamespace(column_names=list(sample), result_rows=[tuple(sample.values())])

    async def client():
        return SimpleNamespace(query=query)

    async def aquery(sql, params):
        assert params == {"p": "mine", "d": 14, "adv": ["advice"]}
        assert sql.count("project_id = :p") == 2
        assert pg._FAILING in sql and pg._REAL in sql
        assert "ts_min >= now() - make_interval(days => :d)" in sql
        return [sample]

    monkeypatch.setattr(ch, "get_async_client", client)
    monkeypatch.setattr(pg, "aquery", aquery)
    for store in [ch, pg]:
        assert await store.agent_metrics("mine", 14, ["advice"]) == [sample]


async def test_routes_filter_registry_by_project_and_window(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Agent.__table__.create(engine)
    AgentVersion.__table__.create(engine)
    with Session(engine) as s:
        for project in ["mine", "other"]:
            s.add(Agent(id=project, project_id=project, slug="bot"))
            for age in (5, 100):
                s.add(
                    AgentVersion(
                        id=f"{project}{age}",
                        agent_id=project,
                        config_hash=f"{project}-{age}",
                        created_at=datetime.now(UTC) - timedelta(days=age),
                    )
                )
        s.commit()

    async def advisory(project):
        assert project == "mine"
        return ["optional"]

    async def metrics(project, days, excluded):
        assert (project, days, excluded) == ("mine", 90, ["optional"])
        return [{"agent_id": "mine"}, {"agent_id": "other"}]

    monkeypatch.setattr(analytics, "SyncSessionLocal", lambda: Session(engine))
    monkeypatch.setattr(analytics, "advisory_score_names", advisory)
    monkeypatch.setattr(analytics.async_reader, "agent_metrics", metrics)
    assert await analytics.compare_agents(999, "mine") == [{"agent_id": "mine", "slug": "bot"}]
    result = await analytics.trend_versions(14, "mine")
    assert result["project_id"] == "mine"
    assert [row["version"] for row in result["versions"]] == ["mine-5"]
    assert not (await analytics.trend_versions(1, "mine"))["versions"]
    engine.dispose()


async def test_clickhouse_version_metrics_window_and_scope(monkeypatch):
    async def query(sql, parameters):
        assert parameters == {
            "p": "mine",
            "a": "bot",
            "d": 7,
            "adv": ["advice"],
            "candidates": ["t"],
        }
        assert sql.count("project_id = {p:String}") == 3
        assert ch._REAL in sql and ch._TRACE_AGENT in sql and "owner_id = {a:String}" in sql
        assert "uniqExactIf(agent_version_id, agent_id = {a:String}" in sql
        assert "min(start_time) >= subtractDays" in sql and "min(start_time) < now()" in sql
        assert ch._ONLINE in sql and "verdict IN ('PASS', 'FAIL')" in sql
        assert "name NOT IN {adv:Array(String)}" in sql
        assert "argMaxIf(trace_id" in sql and "trace_id IN {candidates:Array(String)}" in sql
        return SimpleNamespace(column_names=["version_id"], result_rows=[("v",)])

    async def client():
        return SimpleNamespace(query=query)

    monkeypatch.setattr(ch, "get_async_client", client)
    assert await ch.version_metrics("mine", "bot", 7, ["advice"], ["t"]) == [{"version_id": "v"}]


async def test_version_route_intersects_observations_with_registry_and_ci_candidates(monkeypatch):
    from tracely.infrastructure.db.models import GateCase, GateRun

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    for model in (Agent, AgentVersion, GateRun, GateCase):
        model.__table__.create(engine)
    now = datetime.now(UTC)
    with Session(engine) as s:
        for agent, project in [("a", "mine"), ("b", "mine"), ("x", "foreign")]:
            s.add(Agent(id=agent, project_id=project, slug=agent))
            s.add(
                AgentVersion(
                    id=agent, agent_id=agent, config_hash="v1", created_at=now - timedelta(days=300)
                )
            )
        s.add(AgentVersion(id="unused", agent_id="a", config_hash="v2"))
        for gate, agent, project, age in [
            ("recent", "a", "mine", 1),
            ("earlier", "a", "mine", 2),
            ("old", "a", "mine", 95),
            ("other", "b", "mine", 0),
            ("outside", "a", "foreign", 0),
            ("scenario", "a", "mine", 0),
        ]:
            s.add(
                GateRun(
                    id=gate,
                    agent_id=agent,
                    project_id=project,
                    status="FAIL",
                    created_at=now - timedelta(days=age),
                )
            )
            s.add(
                GateCase(
                    id=gate,
                    gate_run_id=gate,
                    verdict="FAIL",
                    candidate_trace_id=gate,
                    scenario_id="s" if gate == "scenario" else None,
                )
            )
        s.commit()

    async def advisory(project):
        assert project == "mine"
        return ["quality"]

    async def metrics(project, agent, days, excluded, candidates):
        assert (project, agent, days, excluded) == ("mine", "a", 90, ["quality"])
        assert candidates == ["recent", "earlier"]
        return [{"version_id": v, "candidates": ["earlier", "recent"]} for v in ["a", "b", "x"]]

    monkeypatch.setattr(analytics, "SyncSessionLocal", lambda: Session(engine))
    monkeypatch.setattr(analytics, "advisory_score_names", advisory)
    monkeypatch.setattr(analytics.async_reader, "version_metrics", metrics)
    assert await analytics.compare_versions("x", 7, "mine") == []
    assert await analytics.compare_versions("a", 365, "mine") == [
        {"version_id": "a", "version": "v1", "gate": {"id": "recent", "status": "FAIL"}}
    ]
    engine.dispose()
