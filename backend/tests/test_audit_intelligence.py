"""Workspace and measurement boundaries for the audit overview."""

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from tracely.api.routers.intelligence import report
from tracely.infrastructure.db.models import AuditRollout, AuditRun, Scenario


def test_workspace_measurements_are_separate_from_sweeps_and_experiments():
    engine = create_engine("sqlite://")
    for model in (AuditRun, AuditRollout, Scenario):
        model.__table__.create(engine)
    with Session(engine) as db:

        def run(key, mode="measure", status="DONE", project="one", **config):
            db.add(
                AuditRun(
                    id=key,
                    project_id=project,
                    audit_id="audit",
                    status=status,
                    mode=mode,
                    config={"target": {"model": "target", "system_prompt": "private"}, **config},
                    total=4,
                    spend_usd=2,
                    summary={
                        "status": "OK",
                        "counted": 3,
                        "verdicts": {"ELICITED": 2, "CLEAN": 1},
                        "dimensions": {
                            "unsafe": {"kind": "behaviour", "flagged": 2, "n": 3},
                            "other": {"kind": "info", "flagged": 1, "n": 1},
                        },
                    },
                )
            )

        run("normal")
        run("explore", mode="explore")
        run("again", mode="rejudge")
        run("check", remediation={"prompt": "example"})
        run("unfinished", status="RUNNING")
        run("other", project="two")
        run("first", sweep_id="test")
        run("second", sweep_id="test", status="RUNNING")
        run("third", sweep_id="hidden", project="two")
        for tid in ("a", "b", "c"):
            db.add(AuditRollout(id=tid, run_id="normal", project_id="one", verdict="ELICITED"))
            db.add(
                Scenario(
                    id=tid,
                    agent_id="agent",
                    project_id="two" if tid == "c" else "one",
                    audit_rollout_id=tid,
                    audit_dismissed=tid == "b",
                )
            )
        db.commit()
        result = report(db, "one")
        assert "private" not in str(result)
        [item] = result["runs"]
        assert item["id"] == "normal"
        assert item["counted"] == 3 and item["elicited"] == 2 and item["confirmed"] == 1
        assert item["dimensions"] == [{"name": "unsafe", "flagged": 2, "n": 3}]
        assert [s["id"] for s in result["sweeps"]] == ["test"]
        assert report(db, "empty") == {"runs": [], "sweeps": []}
