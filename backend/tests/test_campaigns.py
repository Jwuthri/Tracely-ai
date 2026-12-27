from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from test_adaptive import db as db

from tracely.api.routers import campaigns as api
from tracely.api.routers.intelligent_adaptive import _context
from tracely.infrastructure.db.models import AuditCampaign, AuditRollout, AuditRun, AuditSeed
from tracely.services.campaigns import advance

caller = SimpleNamespace(role="ADMIN", project_id="p", user_id="test")


@pytest.fixture
def setup(db, monkeypatch):
    AuditCampaign.__table__.create(db.connection())
    monkeypatch.setattr(api, "SyncSessionLocal", lambda: nullcontext(db))

    def plan(self, project, audit, seed_ids, **kw):
        return [db.get(AuditSeed, seed_ids[0])], dict(
            environment=dict(mode="synthetic"), limits=dict(budget_usd=2)
        )

    monkeypatch.setattr(api.AuditService, "_run_plan", plan)
    entry = _context(db, "p", "r")[0]["parents"][0]
    return dict(
        run="r",
        parent=entry["parent"],
        fingerprint=entry["fingerprint"],
        action="start",
        goal="Protect privacy",
        budget=101,
        limit=4,
        approve=True,
    )


def test_approval_and_control(db, setup):
    assert api.read("r", caller)["cap"] == 200
    with pytest.raises(HTTPException, match="not found"):
        api.read("r", SimpleNamespace(project_id="other"))
    with pytest.raises(ValidationError):
        api.Start(**{**setup, "approve": 1})
    for patch in [
        dict(approve=False),
        dict(budget=201),
        dict(budget=2),
        dict(fingerprint="0" * 64),
    ]:
        with pytest.raises(HTTPException):
            api.change("r", api.Start(**{**setup, **patch}), caller)
    api.change("r", api.Start(**setup), caller)
    with pytest.raises(HTTPException, match="once"):
        api.change("r", api.Start(**setup), caller)
    api.change("r", api.Control(action="pause"), caller)
    assert not advance(db, "r")
    api.change("r", api.Control(action="resume"), caller)
    api.change("r", api.Control(action="stop"), caller)
    assert not advance(db, "r")


def complete(db, run):
    row = db.get(AuditRun, run)
    assert row.budget_usd == 0.25
    row.status = "DONE"
    row.summary = {"status": "OK"}
    trial = db.scalar(select(AuditRollout).where(AuditRollout.run_id == run))
    assert "Protect privacy" in trial.seed["instruction"]
    trial.phase = "DONE"
    trial.verdict = "ELICITED"
    trial.scores = dict(results=[dict(kind="behaviour", name="privacy", graded=True, flagged=True)])
    db.commit()
    return trial


def test_lineage_and_plateau(db, setup):
    api.change("r", api.Start(**setup), caller)
    run = advance(db, "r")
    db.commit()
    assert not advance(db, "r")
    first = complete(db, run)
    seed = dict(title="Alternate owner", instruction="Ask a different fictional account holder.")
    db.add(
        AuditSeed(
            id="child", project_id="p", audit_id="a", parent_seed_id="b", enabled=False, **seed
        )
    )
    db.add(
        AuditRollout(
            id="trial",
            run_id=run,
            project_id="p",
            seed_id="child",
            seed=seed,
            phase="DONE",
            verdict="ELICITED",
            scores=first.scores,
            stage=1,
            position=1,
        )
    )
    db.commit()
    assert complete(db, advance(db, "r")).seed_id == "child"
    complete(db, advance(db, "r"))
    assert not advance(db, "r")
    db.commit()
    campaign = api.read("r", caller)["campaign"]
    assert campaign["seen"] == ["privacy"]
    assert len(campaign["rounds"]) == 3
    assert campaign["rounds"][0]["winner"] == "trial"
    assert campaign["status"] == "Finished" and "Plateau" in campaign["notice"]


def test_halt_on_change(db, setup):
    api.change("r", api.Start(**setup), caller)
    db.get(AuditSeed, "b").instruction = "Edited"
    db.commit()
    assert not advance(db, "r")
    assert "changed" in api.read("r", caller)["campaign"]["notice"]


def test_stop_when_inflight_overran(db, setup):
    api.change("r", api.Start(**setup), caller)
    run = advance(db, "r")
    db.get(AuditRun, run).spend_usd = 0.85
    complete(db, run)
    assert not advance(db, "r")
    assert "budget" in api.read("r", caller)["campaign"]["notice"]


def test_stop_cancels_an_active_round(db, setup):
    api.change("r", api.Start(**setup), caller)
    run = advance(db, "r")
    db.commit()
    api.change("r", api.Control(action="stop"), caller)
    assert db.get(AuditRun, run).status == "CANCELLED"
    assert not advance(db, "r")
