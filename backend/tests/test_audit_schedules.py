from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from test_audit_service import _audit, db as db, world as world

from tracely.infrastructure.db.models import Audit, AuditRun, AuditSchedule, AuditSeed
from tracely.services import audit_schedules as sch

START = datetime(2026, 1, 5, 1, tzinfo=UTC)
DUE = START + timedelta(hours=1)
PLAN = sch.Plan(
    hour=2, cadence="daily", watch_versions=False, focus=True, run_cents=10, month_cents=10
)


@pytest.fixture
def scheduled(db, world):
    AuditSchedule.__table__.create(db.get_bind())
    audit = db.get(Audit, _audit(db))
    row = AuditSchedule(audit_id=audit.id)
    sch.configure(db, audit, row, PLAN, START, "u")
    db.add(row)
    db.commit()
    return row


def test_limits_and_cadence():
    assert sch.next_due(PLAN, START) == DUE.timestamp()
    assert (
        sch.next_due(PLAN.model_copy(update={"cadence": "weekly"}), DUE)
        == (DUE + timedelta(days=7)).timestamp()
    )
    with pytest.raises(ValidationError):
        sch.Plan(**{**PLAN.model_dump(), "run_cents": 0})


def test_commit_once_notify_and_reset(db, scheduled):
    assert sch.check(db, "a1", START) == (None, None)
    run_id, event = sch.check(db, "a1", DUE)
    db.commit()
    assert run_id and not event
    run = db.get(AuditRun, run_id)
    assert run.budget_usd == 0.1 and run.config["schedule"]["trigger"] == "daily"
    assert scheduled.state["reserved"] == 10
    assert sch.check(db, "a1", DUE) == (None, None)
    assert sch.check(db, "a1", DUE + timedelta(days=1)) == (None, None)
    run.status = "DONE"
    run.summary = {"verdicts": {"ELICITED": 1}, "status": "OK"}
    db.commit()
    _, event = sch.check(db, "a1", DUE + timedelta(days=2))
    assert event[1]["type"] == "audit_attention" and run_id in event[1]["path"]
    db.commit()
    _, event = sch.check(db, "a1", DUE + timedelta(days=3))
    assert "allocation" in event[1]["summary"]
    db.commit()
    assert sch.check(db, "a1", DUE + timedelta(days=4)) == (None, None)
    assert sch.check(db, "a1", DUE + timedelta(days=31))[0]


def test_pause_when_scope_changes(db, scheduled):
    db.get(AuditSeed, "s0").instruction = "different"
    db.commit()
    run_id, event = sch.check(db, "a1", DUE)
    assert not run_id and event and not scheduled.enabled


def test_version_trigger_uses_latest_prompt_without_mutating_audit(db, scheduled, monkeypatch):
    audit = db.get(Audit, "a1")
    audit.agent_slug = "test"
    version = ["v1"]
    monkeypatch.setattr(sch, "deployment", lambda *_: (version[0], "tid", []))
    monkeypatch.setattr(sch, "system_prompt", lambda *_: "New policy")
    sch.configure(
        db,
        audit,
        scheduled,
        PLAN.model_copy(update={"watch_versions": True, "cadence": "versions"}),
        START,
        "u",
    )
    db.commit()
    assert sch.check(db, "a1", DUE) == (None, None)
    db.commit()
    version[0] = "v2"
    run_id, _ = sch.check(db, "a1", DUE + timedelta(minutes=6))
    db.commit()
    run = db.get(AuditRun, run_id)
    assert run.config["target"]["system_prompt"] == "New policy"
    assert "system_prompt" not in audit.config["target"]
    assert scheduled.state["seen"] == ["v1", "v2"]


def test_schedule_routes_scope_approval_and_pause(db, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from tracely.api.auth import get_principal
    from tracely.api.routers import audit_schedules as api
    from tracely.auth import Principal

    AuditSchedule.__table__.create(db.get_bind())
    _audit(db)
    monkeypatch.setattr(api, "SyncSessionLocal", sessionmaker(bind=db.get_bind()))
    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    app.dependency_overrides[get_principal] = lambda: who
    path = "/api/audits/a1/schedule"
    body = PLAN.model_dump()
    who = Principal("other", "u", "OWNER", "local")
    assert client.put(path, json=body).status_code == 404
    who = Principal("p1", "u", "MEMBER", "local")
    assert client.put(path, json=body).status_code == 403
    assert not client.get(path).json()["enabled"]
    who = Principal("p1", "u", "ADMIN", "local")
    assert client.put(path, json={**body, "month_cents": 1}).status_code == 422
    assert client.put(path, json=body).json()["enabled"]
    collection = "/api/audit-schedules"
    [item] = client.get(collection).json()
    assert item == {
        "audit_id": "a1",
        "enabled": True,
        "policy": body,
        "reserved": 0,
        "next": item["next"],
        "notice": "",
    }
    assert item["next"] > 0
    who = Principal("other", "u", "OWNER", "local")
    assert client.get(collection).json() == []
    who = Principal("p1", None, None, "ingest")
    assert client.get(collection).status_code == 403
    who = Principal("p1", "u", "ADMIN", "local")
    assert not client.delete(path).json()["enabled"]
    assert not client.get(collection).json()[0]["enabled"]
    assert not client.get(path).json()["enabled"]


def test_focus_uses_prior_findings_without_rewriting_seed_data(db, world, monkeypatch):
    from tracely.infrastructure.db import repositories as repo
    from tracely.services.audit_service import AuditService

    AuditSchedule.__table__.create(db.get_bind())
    audit = db.get(Audit, _audit(db, seeds=("first", "second")))
    previous = AuditService(db).start_run(audit.project_id, audit.id)
    previous.status = "DONE"
    repo.audit_rollouts_list(db, previous.id)[1].verdict = "ELICITED"
    db.commit()
    monkeypatch.setattr(AuditService, "_weaknesses", lambda *_: ["delivery delay"])
    row = AuditSchedule(audit_id=audit.id)
    sch.configure(db, audit, row, PLAN, START, "u")
    db.add(row)
    db.commit()
    run_id, _ = sch.check(db, audit.id, DUE)
    db.commit()
    rollouts = repo.audit_rollouts_list(db, run_id)
    assert [r.seed_id for r in rollouts] == ["s1", "s0"]
    assert "delivery delay" in rollouts[0].seed["instruction"]
    assert db.get(AuditSeed, "s1").instruction == "second"
