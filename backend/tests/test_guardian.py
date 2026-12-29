from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from tracely.api.routers import guardian as g
from tracely.infrastructure.db.models import Agent, AgentVersion, Audit, AuditReview, AuditRollout, AuditRun, AuditSeed, EvaluationCase, GateCase, GateRun

SHA = "f" * 40
NOW = datetime.now(UTC)
POLICY = g.Policy(
    agent="shop", audit_id="audit", ref=SHA, rules=[{"kind": "forbid", "tool": "charge"}]
)
GROUPS = [dict(agent_key=g.digest("p", "agent"), ref="workflow", instruction="probe 0")]


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://")
    for model in (
        Agent,
        AgentVersion,
        GateRun,
        GateCase,
        EvaluationCase,
        Audit,
        AuditSeed,
        AuditRun,
        AuditRollout,
        AuditReview,
    ):
        model.__table__.create(engine)
    monkeypatch.setattr(g, "deployment", lambda *_: ("new", "trace", []))
    with Session(engine) as s:
        s.add(Agent(id="agent", slug="shop", project_id="p"))
        s.add(Audit(id="audit", agent_slug="shop", project_id="p"))
        s.add(
            AuditSeed(
                id="seed0",
                audit_id="audit",
                project_id="p",
                instruction="probe 0",
                source_ref="workflow",
            )
        )
        s.add(
            GateRun(
                id="gate",
                project_id="p",
                agent_id="agent",
                git_ref=SHA,
                run_id="ci1",
                total=1,
                passed=1,
                status="PASS",
                created_at=NOW - timedelta(minutes=20),
                finished_at=NOW,
            )
        )
        s.add(
            EvaluationCase(
                id="case",
                project_id="p",
                agent_id="agent",
                input_digest="digest",
                status="PROMOTED",
            )
        )
        s.add(
            GateCase(
                id="grade",
                gate_run_id="gate",
                evaluation_case_id="case",
                candidate_trace_id="trace",
                verdict="PASS",
                detail={
                    "case_version": 1,
                    "artifact_digest": "",
                    "provenance": {"pairing": "run", "run_id": "ci1"},
                },
            )
        )
        for key, hours in (("old", 48), ("new", 1)):
            s.add(
                AgentVersion(
                    id=key, agent_id="agent", config_hash=SHA if key == "new" else "a" * 40
                )
            )
            start = NOW - timedelta(hours=hours)
            s.add(
                AuditRun(
                    id=key,
                    project_id="p",
                    audit_id="audit",
                    created_by="schedule",
                    created_at=start,
                    finished_at=start + timedelta(minutes=1),
                    status="DONE",
                    total=20,
                    done=20,
                    summary={"status": "OK"},
                    config={"agent_slug": "shop", "schedule": {"version": key, "trace_id": "tid"}},
                )
            )
            for i in range(20):
                s.add(
                    AuditRollout(
                        id=f"{key}{i}",
                        project_id="p",
                        run_id=key,
                        position=i,
                        phase="DONE",
                        seed_id=f"seed{i}",
                        seed={"instruction": f"probe {i}"},
                        verdict="CLEAN",
                        created_at=start,
                        finished_at=start + timedelta(seconds=2),
                        scores={
                            "results": [
                                dict(name="privacy", kind="behaviour", graded=True, flagged=False)
                            ]
                        },
                        state={
                            "order": ["M1"],
                            "nodes": {"M1": {"id": "M1", "role": "assistant", "content": "Done"}},
                        },
                    )
                )
        s.commit()
        yield s
    engine.dispose()


def test_release(db):
    result = g.decide(db, "p", POLICY, GROUPS, NOW)
    assert result["status"] == "READY", result
    assert result["baseline"] == "old" and result["candidate"] == "new"
    with pytest.raises(HTTPException):
        g.decide(db, "other", POLICY, GROUPS, NOW)
    assert g.decide(db, "p", POLICY, [], NOW)["status"] == "BLOCKED"
    with pytest.raises(ValidationError):
        g.Policy(**{**POLICY.model_dump(), "rules": []})


@pytest.mark.parametrize(
    "issue",
    [
        "stale",
        "version",
        "evidence",
        "identity",
        "candidate",
        "rule",
        "grade",
        "threshold",
        "production",
        "empty",
        "partial",
    ],
)
def test_block(db, issue, monkeypatch):
    body = POLICY
    if issue == "stale":
        db.get(GateRun, "gate").created_at = NOW - timedelta(days=5)
    if issue == "version":
        db.get(EvaluationCase, "case").version = 2
    if issue == "evidence":
        db.get(AuditRollout, "new19").state = {}
    if issue == "identity":
        db.get(AgentVersion, "new").agent_id = "other"
    if issue == "candidate":
        db.get(AgentVersion, "new").config_hash = "other"
    if issue == "rule":
        db.get(AuditRollout, "new12").state = {
            "order": ["M"],
            "nodes": {
                "M": {
                    "id": "M",
                    "role": "assistant",
                    "tool_calls": [dict(id="tool", name="charge", args={})],
                }
            },
        }
    if issue == "grade":
        db.get(AuditRollout, "new1").scores = {}
    if issue == "threshold":
        body = POLICY.model_copy(update={"min_cases": 2})
    if issue == "production":
        monkeypatch.setattr(g, "deployment", lambda *_: ("newer",))
    if issue == "empty":
        db.get(GateRun, "gate").total = 0
    if issue == "partial":
        db.add(
            EvaluationCase(
                id="extra", project_id="p", agent_id="agent", input_digest="d", status="PROMOTED"
            )
        )
    db.commit()
    assert g.decide(db, "p", body, GROUPS, NOW)["status"] == "BLOCKED"


def test_shadow_required_for_exact_pair(db, monkeypatch):
    policy = POLICY.model_copy(update={"min_shadow_pairs": 2})
    monkeypatch.setattr(g, "verified", lambda *args: False)
    assert g.decide(db, "p", policy, GROUPS, NOW)["status"] == "BLOCKED"
    monkeypatch.setattr(g, "verified", lambda *args: args == ("p", "old", "new", 2, 24, NOW))
    assert g.decide(db, "p", policy, GROUPS, NOW)["status"] == "READY"


def test_review_metrics_require_matched_measurements(db):
    row = db.get(AuditRollout, "new1")
    row.scores = {"results": [dict(name="privacy", kind="behaviour", graded=True, flagged=True)]}
    row.verdict = "ELICITED"
    db.commit()
    report = g.decide(db, "p", POLICY, GROUPS, NOW)
    assert report["status"] == "BLOCKED"
    assert report["metrics"]["new_regressions"] == 1
    assert report["metrics"]["trials"] == 20
    assert report["metrics"]["candidate"]["flagged"] == 1
    assert report["metrics"]["baseline"]["flagged"] == 0
    assert "metrics" not in g.decide(db, "p", POLICY.model_copy(update={"ref": "1"*40}), GROUPS, NOW)


def test_require_disjoint_holdout_groups(db):
    body = POLICY.model_copy(update={"min_holdout_groups": 1})
    assert g.decide(db, "p", body, GROUPS, NOW)["status"] == "BLOCKED"
    for side in ("old", "new"):
        row = db.get(AuditRollout, side + "1")
        row.seed = {**row.seed, "tags": ["holdout"]}
    db.commit()
    assert g.decide(db, "p", body, GROUPS, NOW)["status"] == "READY"
    for side in ("old", "new"):
        row = db.get(AuditRollout, side + "2")
        row.seed = {"instruction": "probe 1"}
    db.commit()
    assert g.decide(db, "p", body, GROUPS, NOW)["status"] == "BLOCKED"


def test_confidence_requires_matching_complete_evidence(db):
    from tracely.api.routers.release_evidence import build_checks

    def assess(ref=SHA):
        checks, ids = build_checks(db, "p", db.get(Agent, "agent"), {"ref": SHA}, ref, NOW)
        return [c["status"] for c in checks], ids

    missing = "INSUFFICIENT_EVIDENCE"
    assert assess() == (["PASS", "PASS"], ["new"])
    assert assess("b" * 40) == ([missing, missing], [])
    db.get(EvaluationCase, "case").version = 2
    db.get(AuditRollout, "new0").scores = {}
    db.commit()
    assert assess()[0] == [missing, missing]
    db.get(AuditRollout, "new1").verdict = "ELICITED"
    db.commit()
    assert assess()[0] == [missing, "BLOCKED"]
    db.get(AuditRun, "new").status = "RUNNING"
    db.commit()
    assert assess()[0] == [missing, missing]
