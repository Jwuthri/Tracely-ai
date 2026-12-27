"""Promotion preserves evidence. Only a fully checked gate can close a finding."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from tracely.api.routers import audit_findings as api, scenarios
from tracely.infrastructure.db.models import (
    Agent,
    AgentEndpoint,
    AuditRollout,
    AuditRun,
    GateCase,
    GateRun,
    Scenario,
)
from tracely.services.gate_service import GateService

USER = SimpleNamespace(project_id="p")
REQUEST = api.Promotion(agent_id="a", expectation="Request approval.")


@pytest.fixture
def factory(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    for model in (Agent, AgentEndpoint, AuditRollout, AuditRun, GateCase, GateRun, Scenario):
        model.__table__.create(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(api, "SyncSessionLocal", factory)
    monkeypatch.setattr(scenarios, "SyncSessionLocal", factory)
    with factory() as db:
        db.add_all(
            [
                Agent(id="a", project_id="p", slug="shop"),
                Agent(id="b", project_id="other", slug="notmine"),
                AuditRun(
                    id="run",
                    project_id="p",
                    audit_id="audit",
                    status="DONE",
                    config={"agent_slug": "shop", "behavior": "refund"},
                ),
                AuditRollout(
                    id="r",
                    project_id="p",
                    run_id="run",
                    verdict="ELICITED",
                    phase="DONE",
                    state={
                        "system_prompt": "only after approval",
                        "tools": [{"name": "refund"}],
                        "head": "4",
                        "nodes": {
                            "0": {"role": "user", "content": "abandoned"},
                            "1": {"role": "user", "content": "Order 99"},
                            "2": {"role": "assistant", "content": "OK", "parent": "1"},
                            "3": {"role": "user", "content": "Refund", "parent": "2"},
                            "4": {"role": "assistant", "content": "Done", "parent": "3"},
                        },
                    },
                ),
            ]
        )
        db.commit()
    yield factory
    engine.dispose()


@pytest.mark.asyncio
async def test_promotion_is_frozen_and_opt_in(factory):
    assert api.inspect_finding("r", USER)["agents"] == [dict(id="a", name="shop", configured=False)]
    saved = api.create_finding("r", REQUEST, USER)
    sid = saved["scenario_id"]
    assert saved["status"] == "Open" and not saved["enabled"]
    assert saved["evidence"]["tools"] == [{"name": "refund"}]
    assert len(saved["evidence"]["messages"]) == 4
    with factory() as db:
        assert db.get(Scenario, sid).turns == [
            dict(message=text, expect=REQUEST.expectation, tools=[])
            for text in ("Order 99", "Refund")
        ]
        assert not db.scalar(GateService._scenario_query("p", "a", None))
        db.add(AgentEndpoint(agent_id="a", project_id="p", url="https://test.example"))
        db.commit()
    with pytest.raises(HTTPException) as err:
        api.create_finding("r", REQUEST, USER)
    assert err.value.status_code == 409
    with pytest.raises(HTTPException):
        await scenarios.update_scenario(sid, "p", {"turns": ["replace"]})
    await scenarios.update_scenario(sid, "p", {"enabled": True})
    with factory() as db:
        assert db.scalar(GateService._scenario_query("p", "a", None)).id == sid
        db.delete(db.get(AuditRollout, "r"))
        db.commit()
    assert api.inspect_finding("r", USER)["evidence"] == saved["evidence"]
    review = api.Review(scenario_id=sid, dismissed=True)
    assert api.review_finding("r", review, USER)["status"] == "Dismissed"
    with pytest.raises(HTTPException):
        await scenarios.update_scenario(sid, "p", {"enabled": True})
    assert not api.review_finding("r", review.model_copy(update={"dismissed": False}), USER)[
        "enabled"
    ]


def test_status_requires_completed_gate_and_every_expectation(factory):
    sid = api.create_finding("r", REQUEST, USER)["scenario_id"]
    for index, (verdict, n, expected) in enumerate(
        [
            ("PASS", 1, "Open"),
            ("FAIL", 2, "Open"),
            ("PASS", 2, "Fixed"),
            ("FAIL", 2, "Regressed"),
            ("UNGRADED", 0, "Open"),
        ]
    ):
        with factory() as db:
            now = datetime.now(UTC) + timedelta(days=index)
            db.add(
                GateRun(
                    id=str(index),
                    project_id="p",
                    agent_id="a",
                    created_at=now,
                    finished_at=now,
                    status=verdict,
                )
            )
            db.add(
                GateCase(
                    id=str(index),
                    gate_run_id=str(index),
                    scenario_id=sid,
                    verdict=verdict,
                    candidate_trace_id="conv",
                    detail={"trace_ids": ["a", "b"], "expectations": n},
                )
            )
            db.commit()
        assert api.inspect_finding("r", USER)["status"] == expected


def test_only_scoped_confirmed_findings(factory):
    for owner, body in [
        (SimpleNamespace(project_id="other"), REQUEST),
        (USER, REQUEST.model_copy(update={"agent_id": "b"})),
        (USER, REQUEST.model_copy(update={"enabled": True})),
    ]:
        with pytest.raises(HTTPException):
            api.create_finding("r", body, owner)
    with factory() as db:
        db.get(AuditRollout, "r").verdict = "INVALID"
        db.commit()
        assert not db.scalar(select(Scenario))
    with pytest.raises(HTTPException):
        api.create_finding("r", REQUEST, USER)


@pytest.mark.parametrize(
    "node", [{"parent": "x"}, {"parent": "missing"}, {"attachments": ["image"]}]
)
def test_incomplete_or_media_branch_rejected(node):
    with pytest.raises(HTTPException):
        api._branch({"nodes": {"x": node}, "head": "x"})
