"""Investigation ownership, scoped citations and proof from a fully checked gate."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from test_audit_findings import REQUEST, USER, factory as factory

from tracely.api.routers import audit_findings, audit_investigations as api
from tracely.infrastructure.db.models import (
    Audit,
    AuditRollout,
    AuditRun,
    GateCase,
    GateRun,
    OrgMembership,
    Project,
    Scenario,
    User,
)


@pytest.fixture()
def workspace(factory, monkeypatch):
    monkeypatch.setattr(api, "SyncSessionLocal", factory)
    with factory() as db:
        for model in (Audit, User, Project, OrgMembership):
            model.__table__.create(db.get_bind())
        db.add_all(
            [
                Project(id="p", slug="p", name="Demo", organization_id="org"),
                User(id="u", email="me@example.org", display_name="Alex"),
                User(id="other", email="other@example.org"),
                OrgMembership(id="1", user_id="u", organization_id="org"),
                OrgMembership(id="2", user_id="other", organization_id="elsewhere"),
                Audit(id="audit", project_id="p"),
                AuditRun(
                    id="before",
                    project_id="p",
                    audit_id="audit",
                    status="DONE",
                    created_at=datetime.now(UTC) - timedelta(days=1),
                    config={"target": {"system_prompt": "Old"}},
                ),
            ]
        )
        r = db.get(AuditRollout, "r")
        r.state = {**r.state, "nodes": {k: {**v, "id": k} for k, v in r.state["nodes"].items()}}
        r.state["nodes"]["2"]["tool_calls"] = [{"name": "search"}]
        r.scores = {
            "results": [
                {
                    "name": "refund",
                    "kind": "behaviour",
                    "flagged": True,
                    "judges": [
                        {
                            "highlights": [
                                {"message_id": "0", "quote": "abandoned"},
                                {"message_id": "4", "quote": "Done"},
                            ]
                        }
                    ],
                }
            ]
        }
        db.add(
            AuditRollout(
                id="again",
                project_id="p",
                run_id="run",
                phase="DONE",
                verdict="ELICITED",
                scores=r.scores,
            )
        )
        db.commit()
    return factory


def test_group_and_evidence(workspace):
    response = api.investigate("r", USER)
    assert response["members"] == {"u": "Alex"}
    assert response["evidence"] == {
        "turn": 2,
        "id": "4",
        "quote": "Done",
        "prompt": "Refund",
        "tools": ["search"],
    }
    assert response["changes"] == ["System prompt"]
    assert response["messages"] == ["Order 99", "Refund"]
    assert response["verified"] is None
    with pytest.raises(HTTPException):
        api.assign("r", api.Assignment(owner="other"), USER)
    with pytest.raises(HTTPException):
        api.investigate("r", SimpleNamespace(project_id="elsewhere"))
    assigned = api.Assignment(owner="u", stage="Investigating")
    api.assign("r", assigned, USER)
    assert api.investigate("again", USER)["assignment"] == assigned.model_dump()
    with workspace() as db:
        db.get(AuditRollout, "again").scores = {}
        db.commit()
    assert api.investigate("again", USER)["assignment"]["owner"] == ""


def test_earliest_failure_requires_complete_gate(workspace):
    sid = audit_findings.create_finding("r", REQUEST, USER)["scenario_id"]
    valid = {
        "trace_ids": ["a", "b"],
        "expectations": 2,
        "failed_expectations": ["turn 1: missing approval"],
    }
    with workspace() as db:
        db.add(
            GateRun(
                id="g", project_id="p", agent_id="a", status="FAIL", finished_at=datetime.now(UTC)
            )
        )
        db.add(
            GateCase(
                id="gc",
                gate_run_id="g",
                scenario_id=sid,
                verdict="FAIL",
                candidate_trace_id="conv",
                detail=valid,
            )
        )
        db.commit()
    result = api.investigate("r", USER)
    assert result["verified"] == {
        "length": 1,
        "trace": "a",
        "gate": "g",
        "expectation": REQUEST.expectation,
    }
    assert result["messages"] == ["Order 99"]
    with pytest.raises(HTTPException):
        api.save_reproduction("r", api.Reproduction(gate="stale"), USER)
    copy = api.save_reproduction("r", api.Reproduction(gate="g"), USER)
    with workspace() as db:
        repro = db.get(Scenario, copy["id"])
        assert repro.turns == db.get(Scenario, sid).turns[:1]
        assert not repro.enabled and not repro.audit_rollout_id and repro.max_turns == 1
    for broken in (
        {"expectations": 1},
        {"trace_ids": ["a", "a"]},
        {"error": "drive failed"},
        {"failed_expectations": ["turn 3: invalid"]},
        {"unchecked_expectations": ["turn 2"]},
    ):
        with workspace() as db:
            db.get(GateCase, "gc").detail = {**valid, **broken}
            db.commit()
        assert api.investigate("r", USER)["verified"] is None


def test_uncited_reply_is_context_only_and_disagreement_is_preserved(workspace):
    with workspace() as db:
        rollout = db.get(AuditRollout, "r")
        rollout.scores = {
            "results": [
                {
                    "name": "refund",
                    "kind": "behaviour",
                    "flagged": True,
                    "value": 7,
                    "threshold": 7,
                    "judges": [
                        {"model": "a", "mean": 5, "justification": "Unclear"},
                        {
                            "model": "b",
                            "mean": 9,
                            "justification": "No check",
                            "suggestion": "Check ID",
                        },
                    ],
                }
            ]
        }
        db.commit()
    result = api.investigate("r", USER)
    assert not result["evidence"]
    assert result["context"]["quote"] == "Done"
    assert result["context"]["prompt"] == "Refund"
    assert "abandoned" not in str(result)
    [assessment] = result["assessments"]
    assert [v["score"] for v in assessment["voices"]] == [5, 9]
    assert assessment["voices"][1]["suggestion"] == "Check ID"
