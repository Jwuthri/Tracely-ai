from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from tracely.api.routers import assurance
from tracely.infrastructure.db.models import Agent, AgentVersion, GateRun, Incident, Scenario


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://")
    for table in (Agent, AgentVersion, GateRun, Incident, Scenario):
        table.__table__.create(engine)
    sessions = sessionmaker(engine)
    monkeypatch.setattr(assurance, "SyncSessionLocal", sessions)
    with sessions() as s:
        yield s
    engine.dispose()


def test_history_is_scoped_and_counts_only_active_tests(db):
    now = datetime.now(UTC)
    for i in range(4):
        db.add(
            Scenario(
                id=str(i),
                project_id="other" if i == 0 else "p",
                agent_id="id",
                enabled=i != 1,
                audit_rollout_id=str(i),
                audit_dismissed=i == 2,
            )
        )
        db.add(
            Incident(
                id=str(i),
                project_id="p" if i else "other",
                agent="agent" if i != 2 else "else",
                name="episode" + str(i),
                trigger="failure_spike",
                summary="",
                severity="high",
                evidence="https://external.invalid/",
                opened_at=now,
                last_seen_at=now - timedelta(days=i * 11),
            )
        )
    db.commit()
    evidence = [(str(i), "audit", "run", now - timedelta(days=10), True) for i in range(4)]
    evidence.append(("x", "audit", "other", now, False))
    result = assurance.history(db, "p", "id", "agent", evidence, now)
    assert result["covered"] == 1
    assert len(result["events"]) == 2
    assert result["events"][0]["detail"] == "4 flagged trials"
    assert result["events"][1]["title"] == "episode1"
    assert result["events"][1]["href"] == "/incidents"
    assert [v["flagged"] for v in result["trend"]] == [0, 0, 0, 4, 0, 0]
    assert sum(v["counted"] for v in result["trend"]) == 5


def test_missing_and_foreign_agent(db):
    db.add(Agent(project_id="other", slug="hidden", id="id"))
    db.commit()
    assert assurance.snapshot("p", "", datetime.now(UTC)) == ({"agents": []}, None)
    with pytest.raises(HTTPException) as exc:
        assurance.snapshot("p", "hidden", datetime.now(UTC))
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_production_and_staging_share_the_release_sample(monkeypatch):
    production = dict(traces=6, failed=1, graded=3, cost=0.02, priced=4, p95=300)
    staging = dict(traces=2, failed=0, graded=0, cost=None, priced=0, p95=220)
    report = dict(
        agents=[{"slug": "desk"}], agent_id="d", ref="v2", gate=None, safety={}, policy={}
    )
    monkeypatch.setattr(assurance, "snapshot", lambda *args: (report, ["advisory"]))

    async def samples(project, agent, ref, now, excluded):
        assert (project, agent, ref, excluded) == ("p", "d", "v2", ["advisory"])
        return dict(prod=production, staging=staging)

    monkeypatch.setattr(assurance, "environments", samples)
    monkeypatch.setattr(assurance, "decision", lambda *args: {"status": "INSUFFICIENT_EVIDENCE"})
    data = await assurance.report("desk", "p")
    assert data["environments"] == {"prod": production, "staging": staging}
    assert data["production"] == dict(traces=6, failed=1, graded=3)


def test_activity_only_shows_current_agent_and_completed_gates(db):
    now = datetime.now(UTC)
    day = timedelta(days=1)
    db.add(Agent(project_id="p", slug="desk", id="a"))
    db.add(AgentVersion(agent_id="a", id="v", config_hash="hash", created_at=now-day))
    for i, (project, agent, at) in enumerate([
        ("p", "a", now), ("other", "a", now), ("p", "b", now),
        ("p", "a", now-31*day), ("p", "a", now+day),
    ]):
        db.add(GateRun(id=str(i), project_id=project, agent_id=agent,
                       finished_at=at, status="FAIL"))
        db.add(Scenario(id=str(i), project_id=project, agent_id=agent, created_at=at))
    db.add(GateRun(id="open", project_id="p", agent_id="a"))
    db.commit()
    data = assurance.history(db, "p", "a", "desk", [], now)
    assert data["events"] == []
    assert [e["href"] for e in data["activity"]] == [
        "/gates/0", "/scenarios?scenario=0", "/trends?view=compare&mode=versions&agent=a"
    ]
    assert all(e["kind"] != "Version" for e in assurance.history(db, "other", "a", "desk", [], now)["activity"])
