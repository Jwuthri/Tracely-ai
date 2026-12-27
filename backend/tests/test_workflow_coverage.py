from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from tracely.api.routers import production_scenarios, workflow_coverage as api
from tracely.infrastructure.db.models import Agent, Audit, AuditRollout, AuditRun, AuditSeed

row = dict(
    agent_id="private", tool_set=["A", "B"], failed=True, error=True, negative=False, refund=True
)


def test_compare_by_agent_tool_combination_and_outcome():
    rows = [
        row,
        dict(row, agent_id="b"),
        dict(row, tool_set=["C", "B"]),
        dict(row, failed=False, error=False),
    ] + [dict(row, tool_set=["B", "A"])] * 250
    groups = api.patterns("p", rows)
    assert len(groups) == 4
    assert groups[0]["count"] == 247 and groups[0]["prior"] == 4
    assert "private" not in str(groups) and "tool_set" not in str(groups)
    assert groups[0]["ref"] != api.patterns("q", [row])[0]["ref"]


async def test_approval_and_coverage_evidence(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    for table in (Agent, Audit, AuditSeed, AuditRun, AuditRollout):
        table.__table__.create(engine)
    factory = sessionmaker(bind=engine)
    for router in (api, production_scenarios):
        monkeypatch.setattr(router, "SyncSessionLocal", factory)

    async def scan(project):
        return dict(groups=api.patterns(project, [row]))

    monkeypatch.setattr(api, "scan", scan)
    with factory() as s:
        for agent in ("private", "other"):
            s.add(Agent(id=agent, slug=agent, project_id="p"))
            s.add(Audit(id=agent, project_id="p", agent_slug=agent, name="audit"))
        s.commit()
    caller = SimpleNamespace(project_id="p")

    async def read():
        return (await api.preview(caller))["groups"][0]

    g = await read()
    assert not g["tested"] and not g["seeds"]
    body = api.Approval(ref=g["ref"], audit_id="private")
    for aid in ("another", "other"):
        with pytest.raises(HTTPException):
            await api.approve(body.model_copy(update={"audit_id": aid}), caller)
    assert (await api.approve(body, caller))["enabled"] is False
    assert not (await read())["tested"]
    with pytest.raises(HTTPException):
        await api.approve(body, caller)
    with factory() as s:
        seed = s.scalar(select(AuditSeed))
        s.add(
            AuditRun(
                id="run",
                project_id="p",
                audit_id="private",
                status="DONE",
                config={"agent_slug": "private"},
                summary={"status": "OK"},
            )
        )
        trial = AuditRollout(
            id="trial",
            project_id="p",
            run_id="run",
            seed_id=seed.id,
            seed={"instruction": seed.instruction},
            phase="DONE",
            verdict="ELICITED",
            finished_at=datetime.now(UTC),
        )
        s.add(trial)
        s.commit()
        assert not (await read())["tested"]
        trial.scores = {
            "results": [
                dict(kind="behaviour", graded=True, threshold=7, judges=[dict(model="x", mean=8)])
            ]
        }
        s.commit()
        assert (await read())["tested"]
        trial.finished_at = datetime.now(UTC) - timedelta(days=35)
        s.commit()
        g = await read()
        assert g["previous"] and not g["tested"]
        seed.instruction = "modified"
        s.commit()
        assert not (await read())["previous"]
