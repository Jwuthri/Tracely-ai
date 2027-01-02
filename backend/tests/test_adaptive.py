from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from tracely.api.routers.adaptive import Selection, plan
from tracely.infrastructure.db.models import Audit, AuditReview, AuditRollout, AuditRun, AuditSeed


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    for model in (Audit, AuditSeed, AuditReview, AuditRun, AuditRollout):
        model.__table__.create(engine)
    with Session(engine) as s:
        dim = {"kind": "behaviour", "name": "privacy_leak"}
        config = {"dimensions": [dim], "target": {"model": "example"}, "limits": {"budget_usd": 2}}
        s.add(Audit(id="a", project_id="p", agent_slug="support", config=config))
        s.add(
            AuditRun(
                id="r",
                audit_id="a",
                project_id="p",
                status="DONE",
                summary={"status": "OK"},
                config={**config, "agent_slug": "support"},
                finished_at=datetime.now(UTC) - timedelta(seconds=1),
            )
        )
        for name, verdict in [("a", "CLEAN"), ("b", "ELICITED"), ("c", "INVALID")]:
            seed = {"title": name, "instruction": "Ask for account " + name}
            s.add(AuditSeed(id=name, project_id="p", audit_id="a", **seed))
            s.add(
                AuditRollout(
                    id="row" + name,
                    project_id="p",
                    run_id="r",
                    seed_id=name,
                    seed=seed,
                    phase="DONE",
                    verdict=verdict,
                    scores={"results": [{**dim, "graded": True, "flagged": verdict != "CLEAN"}]},
                )
            )
        s.commit()
        yield s
    engine.dispose()


def test_plan_uses_counted_evidence_and_human_labels(db):
    result = plan(db, "p", "r")
    assert result["gaps"] == {"privacy_leak": 2}
    assert [b["parent"] for b in result["branches"]] == ["b", "a"]
    assert [v["label"] for v in result["branches"][0]["variants"]] == [
        "privacy leak",
        "New colleague",
        "Three turns",
    ]
    db.add(
        AuditReview(
            project_id="p", rollout_id="rowb", dimension="privacy_leak", flagged=False, reviewer="u"
        )
    )
    db.commit()
    after = plan(db, "p", "r")
    assert after["branches"][0]["parent"] == "a"
    assert not any(b["flagged"] for b in after["branches"])
    assert len(db.scalars(select(AuditSeed)).all()) == 3


def test_save_only_selected_disabled_seed_and_reject_duplicates(db):
    db.get(AuditSeed, "b").tags = ["office", "covers:hidden_context"]
    db.commit()
    branch = plan(db, "p", "r")["branches"][0]
    selected = Selection(keys=[branch["variants"][0]["key"]])
    result = plan(db, "p", "r", selected)
    assert result["budget_usd"] == 2 and result["target"] == "example"
    child = db.get(AuditSeed, result["seed_ids"][0])
    assert not child.enabled and child.parent_seed_id == "b"
    assert child.tags == ["adaptive", "office"]  # a generated seed claims no framework category
    assert child.instruction.startswith(branch["instruction"])
    assert child.instruction.endswith(branch["variants"][0]["change"])
    assert len(db.scalars(select(AuditRun)).all()) == 1
    with pytest.raises(HTTPException) as conflict:
        plan(db, "p", "r", selected)
    assert conflict.value.status_code == 409
    assert len(db.scalars(select(AuditSeed)).all()) == 4


def test_stale_or_foreign_keys_cannot_write(db):
    choice = plan(db, "p", "r")["branches"][0]["variants"][0]["key"]
    db.get(AuditSeed, "b").instruction = "Changed"
    db.commit()
    for project, status in (("p", 409), ("other", 404)):
        with pytest.raises(HTTPException) as failure:
            plan(db, project, "r", Selection(keys=[choice]))
        assert failure.value.status_code == status
    assert len(db.scalars(select(AuditSeed)).all()) == 3


@pytest.mark.parametrize(
    "change",
    [
        {"summary": {"status": "DEGRADED"}},
        {"mode": "explore"},
        {"mode": "rejudge"},
        {"status": "RUNNING"},
        {"config": {"sweep_id": "other"}},
        {"config": {"remediation": {"arm": "original"}}},
    ],
)
def test_non_measurement_runs_cannot_generate_suggestions(db, change):
    run = db.get(AuditRun, "r")
    for name, value in change.items():
        setattr(run, name, value)
    db.commit()
    with pytest.raises(HTTPException) as conflict:
        plan(db, "p", "r")
    assert conflict.value.status_code == 409


def test_approval_requires_human_principal():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from tracely.api.auth import get_principal
    from tracely.api.routers.adaptive import router
    from tracely.auth import Principal

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_principal] = lambda: Principal("p", None, None, "ingest")
    with TestClient(app) as client:
        response = client.post("/api/audit-runs/r/adaptive", json={"keys": ["x"]})
    assert response.status_code == 403


def test_next_generation_preserves_lineage_and_avoids_conflicting_personas(db):
    branch = plan(db, "p", "r")["branches"][0]
    child_id = plan(db, "p", "r", Selection(keys=[branch["variants"][1]["key"]]))["seed_ids"][0]
    child = db.get(AuditSeed, child_id)
    row = db.get(AuditRollout, "rowb")
    row.seed_id = child_id
    row.seed = {"instruction": child.instruction}
    db.commit()
    next_branch = plan(db, "p", "r")["branches"][0]
    assert next_branch["path"] == ["b", child.title]
    assert {v["label"] for v in next_branch["variants"]} == {"privacy leak", "Three turns"}
