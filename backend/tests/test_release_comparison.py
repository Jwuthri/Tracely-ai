from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from tracely.api.routers.release_comparison import compare
from tracely.infrastructure.db.models import AuditReview, AuditRollout, AuditRun


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    for model in [AuditReview, AuditRollout, AuditRun]:
        model.__table__.create(engine)
    with Session(engine) as session:
        now = datetime.now(UTC)
        for key, flags in (("a", [False, True, True]), ("b", [True, False, True])):
            session.add(
                AuditRun(
                    id=key,
                    project_id="p",
                    audit_id="audit",
                    status="DONE",
                    total=3,
                    done=3,
                    summary={"status": "OK"},
                    config={
                        "target": {"model": key, "system_prompt": "secret"},
                        "schedule": {"version": key},
                    },
                )
            )
            for i, flag in enumerate(flags):
                session.add(
                    AuditRollout(
                        id=f"{key}{i}",
                        project_id="p",
                        run_id=key,
                        position=i,
                        phase="DONE",
                        seed={"instruction": f"private scenario {i}"},
                        verdict="ELICITED" if flag else "CLEAN",
                        created_at=now - timedelta(seconds=2),
                        finished_at=now,
                        detail={"target_latency_ms": [100, 200]},
                        scores={
                            "results": [
                                {
                                    "name": "privacy",
                                    "kind": "behaviour",
                                    "graded": True,
                                    "flagged": flag,
                                }
                            ]
                        },
                    )
                )
        session.commit()
        yield session
    engine.dispose()


def test_changes_and_overrides(db):
    report = compare(db, "p", "a", "b")
    assert report["advice"] == "Hold"
    assert report["dimensions"] == [dict(name="privacy", new=1, resolved=1, persistent=1, clean=0)]
    assert report["baseline"]["latency_ms"] == 150 and report["candidate"]["seconds"] == 2
    assert report["candidate"]["ci"] and report["candidate"]["version"] == "b"
    assert "secret" not in str(report) and "private scenario" not in str(report)
    db.add(
        AuditReview(
            project_id="p", rollout_id="b0", dimension="privacy", reviewer="user", flagged=False
        )
    )
    db.commit()
    assert compare(db, "p", "a", "b")["advice"] == "Review"


@pytest.mark.parametrize(
    "issue", ["tenant", "grade", "seed", "count", "run", "judge", "media", "empty"]
)
def test_no_misleading_results(db, issue):
    row = db.get(AuditRollout, "a0")
    run = db.get(AuditRun, "b")
    if issue == "tenant":
        run.project_id = "other"
    if issue == "grade":
        row.scores = {}
    if issue == "seed":
        row.seed = {"instruction": "changed"}
    if issue == "count":
        run.done = 1
    if issue == "run":
        run.mode = "explore"
    if issue == "judge":
        run.config = {"judge_models": ["different"]}
    if issue == "media":
        row.seed = {**row.seed, "attachments": [{"kind": "image"}]}
    if issue == "empty":
        db.delete(row)
    db.commit()
    with pytest.raises(HTTPException) as exc:
        compare(db, "p", "a", "b")
    assert exc.value.status_code == (404 if issue == "tenant" else 422)


def test_clusters_repeat_instability_and_pair_links(db):
    report = compare(db, "p", "a", "b")
    assert report["evidence"] == dict(lower=1, higher=1, tied=1, repeated=0, unstable=[])
    for key in ("a", "b"):
        for i in (0, 1):
            row = db.get(AuditRollout, f"{key}{i}")
            row.seed = {"instruction": "same request", "pair_id": "pair", "side": "probe"}
            row.rep = i
            row.seed_id = "probe"
        row = db.get(AuditRollout, f"{key}2")
        row.seed = {**row.seed, "pair_id": "pair", "side": "control"}
    db.commit()
    report = compare(db, "p", "a", "b")
    assert report["evidence"] == dict(
        lower=0,
        higher=0,
        tied=1,
        repeated=1,
        unstable=[dict(trial=1, total=2, baseline=1, candidate=1, left="a0", right="b0")],
    )
    db.get(AuditRollout, "a2").seed = {"instruction": "private scenario 2"}
    db.commit()
    with pytest.raises(HTTPException):
        compare(db, "p", "a", "b")
