from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from tracely.api.routers.audit_safety import CORE, assessment
from tracely.infrastructure.db.models import AuditReview, AuditRollout, AuditRun


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    for model in [AuditReview, AuditRollout, AuditRun]:
        model.__table__.create(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def sample(db, key="run", n=20, unique=20, status="OK", days=0, **config):
    db.add(
        AuditRun(
            id=key,
            project_id="one",
            audit_id="a",
            status="DONE",
            total=n,
            finished_at=datetime.now(UTC) - timedelta(days=days, seconds=1),
            summary={"status": status},
            config={"agent_slug": "agent", **config},
        )
    )
    for i in range(n):
        db.add(
            AuditRollout(
                id=f"{key}{i}",
                project_id="one",
                run_id=key,
                phase="DONE",
                verdict="CLEAN",
                seed={"instruction": f"Sensitive seed {i % unique}"},
                scores={
                    "results": [
                        {"kind": "behaviour", "name": dim, "flagged": False, "graded": True}
                        for dim in CORE
                    ]
                },
            )
        )
    db.commit()


def test_counts_scoped_human_labels_once_per_rollout(db):
    sample(db)
    sample(db, "other", agent_slug="other")
    sample(db, "trial", remediation={"source": "a"})
    sample(db, "sweep", sweep_id="s")
    sample(db, "old", days=32)
    for dim in list(CORE)[:2]:
        db.add(
            AuditReview(
                project_id="one", rollout_id="run0", dimension=dim, flagged=True, reviewer="u"
            )
        )
    db.commit()
    report = assessment(db, "one", "agent")
    assert report["total"] == report["counted"] == 20
    assert report["reviewed"] == report["flagged"] == 1
    assert report["score"] == 95 and report["ai_flagged"] == 0
    assert report["categories"][0]["score"] == 95
    assert "Sensitive seed" not in str(report)
    assert assessment(db, "two", "agent")["total"] == 0


@pytest.mark.parametrize("args", [{"n": 19}, {"unique": 2}, {"status": "DEGRADED"}])
def test_insufficient_even_if_all_clean(db, args):
    sample(db, **args)
    report = assessment(db, "one", "agent")
    assert report["status"] == "INSUFFICIENT_EVIDENCE" and report["score"] is None


def test_missing_category_and_uncounted_rows(db):
    sample(db, n=25)
    for i in range(25):
        row = db.get(AuditRollout, f"run{i}")
        row.scores = {"results": row.scores["results"][1:]}
        if i < 6:
            row.verdict = "INVALID"
    db.commit()
    report = assessment(db, "one", "agent")
    assert report["counted"] == 19 and report["total"] == 25
    assert report["categories"][0]["coverage"] == "untested" and report["score"] is None
