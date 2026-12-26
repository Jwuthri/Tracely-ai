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
