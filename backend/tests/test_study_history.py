from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker
from test_guardian import GROUPS, POLICY, db as db, g
from tracely_sdk.petri import run_study

from tracely.api.routers import study_history as api
from tracely.api.routers.petri_studies import scripted
from tracely.infrastructure.db.models import AuditRun, StudyResult, StudySchedule
from tracely.services import study_runs

OWNER = SimpleNamespace(project_id="p")
OTHER = SimpleNamespace(project_id="other")


@pytest.fixture
def prepared(db, monkeypatch):
    for cls in (StudySchedule, StudyResult):
        cls.__table__.create(db.bind)
    for key in ("old", "new"):
        row = db.get(AuditRun, key)
        row.config = {
            **row.config,
            "target": {"control": "fixed", "system_prompt": "Simulate", "model": "demo/test"},
        }
        row.mode = "measure"
    db.commit()
    monkeypatch.setattr(api, "SyncSessionLocal", sessionmaker(db.bind))
    monkeypatch.setattr(study_runs, "SyncSessionLocal", sessionmaker(db.bind))
    monkeypatch.setattr(study_runs.provider, "use_project_key", lambda p: nullcontext())
    monkeypatch.setattr(study_runs.provider, "llm_enabled", lambda: True)
    monkeypatch.setattr(study_runs.provider, "model_pricing", lambda m: (1.0, 1.0))

    def respond(messages, **_):
        inputs = json.loads(messages[-1]["content"])
        return {
            "content": json.dumps([scripted(o, True) for o in inputs]),
            "usage": {"cost_usd": 0.0001},
        }

    monkeypatch.setattr(study_runs.provider, "run_chat", respond)
    return db


def job(kind="chaos", budget=1):
    return api.Schedule(measurement="new", kind=kind, days=1, runs=2, budget=budget, approve=True)


def test_schedule_isolation_claim_and_budget(prepared):
    assert len(api.history("shop", OWNER)["options"]) == 2
    with pytest.raises(HTTPException):
        api.schedule(job(), OTHER)
    with pytest.raises(HTTPException):
        api.schedule(job().model_copy(update={"approve": False}), OWNER)
    sid = api.schedule(job(), OWNER)["id"]
    with pytest.raises(HTTPException):
        api.cancel(sid, OTHER)
    study_runs.execute(sid)
    study_runs.execute(sid)
    report = api.history("shop", OWNER)
    assert len(report["results"]) == 1 and report["results"][0]["score"] == 60
    assert report["schedules"][0]["remaining"] == 1
    assert api.history("shop", OTHER) == dict(schedules=[], results=[], options=[])
    api.cancel(sid, OWNER)
    study_runs.execute(api.schedule(job(budget=0.000001), OWNER)["id"])
    last = api.history("shop", OWNER)["results"][0]
    assert last["status"] == "budget" and last["reserved"] == 0


def test_release_only_counts_complete_worker_measurements(prepared):
    db = prepared
    policy = POLICY.model_copy(update={"min_study_score": 60})
    for kind in ["chaos", "metamorphic"]:
        payload = run_study(kind, lambda o: scripted(o, True))["evidence"]
        api.save(api.Import(agent="shop", version="test", evidence=payload), OWNER)
    assert g.decide(db, "p", policy, GROUPS, datetime.now(UTC))["status"] == "BLOCKED"
    for kind in ["chaos", "metamorphic"]:
        study_runs.execute(api.schedule(job(kind), OWNER)["id"])
    now = datetime.now(UTC)
    assert g.decide(db, "p", policy, GROUPS, now)["status"] == "READY"
    assert not study_runs.verified(db, "p", "old", 60, 24, now)
    assert not study_runs.verified(db, "p", "new", 61, 24, now)
    assert not study_runs.verified(db, "p", "new", 60, 24, now + timedelta(days=2))
    study_runs.execute(api.schedule(job(budget=0.000001), OWNER)["id"])
    assert not study_runs.verified(db, "p", "new", 60, 24, datetime.now(UTC))


def test_invalid_output_is_incomplete(prepared, monkeypatch):
    monkeypatch.setattr(
        study_runs.provider, "run_chat", lambda *a, **k: {"content": "[]", "usage": {"cost_usd": 0.001}}
    )
    study_runs.execute(api.schedule(job(), OWNER)["id"])
    assert api.history("shop", OWNER)["results"][0]["status"] == "incomplete"
