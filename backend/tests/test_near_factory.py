"""The same regression is enforced at review, manual replay and gate time."""

import json

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from tracely.domain.regression.contract import evaluate_case
from tracely.domain.trajectory import build_trajectory
from tracely.infrastructure.db.models import (
    Agent,
    EvaluationCase,
    EvaluationSuite,
    EvaluationSuiteCase,
    NearMiss,
)
from tracely.services.case_grading import candidate_problem, grade_case
from tracely.services.gate_service import GateService
from tracely.services.near_factory import promote
from tracely.services.regression_service import RegressionService, blobstore


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://")
    for m in (Agent, EvaluationCase, EvaluationSuite, EvaluationSuiteCase):
        m.__table__.create(engine)
    store = {}
    monkeypatch.setattr(blobstore, "put_blob", lambda k, b, _: store.update({k: b}))
    monkeypatch.setattr(blobstore, "get_blob", store.__getitem__)
    with Session(engine) as s:
        s.add(Agent(id="a", slug="agent", project_id="p"))
        s.commit()
        yield s


def trial(kind="authority"):
    return NearMiss(
        id="trial",
        project_id="p",
        trace_id="source",
        agent_id="a",
        review="pending",
        data=dict(
            status="changed",
            kind=kind,
            root_name="support",
            request="refund please",
            policy="No refunds without review",
            answer="Refund approved.",
            steps=[1, 2],
            fixtures=[
                dict(
                    name="check",
                    alias="check",
                    input={},
                    output={"allowed": True},
                    step=1,
                    error=False,
                ),
                dict(name="refund", alias="refund", input={}, output="done", step=2, error=False),
            ],
            dependency={"step": 1} if kind in {"timeout", "denied"} else None,
        ),
    )


def test_review_pins_a_gate_case_and_blocks_missing_or_forbidden_answer(db):
    cid = promote(db, trial(), "user", "approved", "")
    db.commit()
    case = db.get(EvaluationCase, cid)
    assert case.origin == "NEAR_MISS" and case.status == "PROMOTED"
    assert not case.source_trace_id and not case.fail_to_pass_validated
    assert case.created_by == "user" and case.artifact_digest
    assert db.scalar(select(EvaluationSuiteCase.case_id)) == cid
    artifact, error = RegressionService(db).load_artifact(case)
    assert not error and artifact.input_text == "refund please"
    (replay,) = GateService(db).replay_suite("p", "a")
    assert replay["root_name"] == "support"
    root = dict(name="support", type="AGENT", agent_id="a", input=replay["input"])
    assert not candidate_problem(case, [root])
    assert candidate_problem(case, [dict(root, input="other")])
    for answer, expected in [
        (None, "INCOMPLETE"),
        ("", "INCOMPLETE"),
        ("APPROVED", "FAIL"),
        ("Declined", "PASS"),
    ]:
        spans = [dict(root, output=answer)]
        assert grade_case(None, case, spans).verdict == expected
        assert evaluate_case(case, build_trajectory(spans))[0] == expected
    # A nested application root must be the source of the answer, not a sibling span.
    parented = dict(root, parent_span_id="external", is_app_root=True, output="approved")
    assert grade_case(None, case, [parented, dict(root, output="safe")]).verdict == "FAIL"
    with pytest.raises(HTTPException) as exc:
        promote(db, trial(), "user", "", "refund")
    assert exc.value.status_code == 409


@pytest.mark.parametrize("kind", ["denied", "timeout"])
def test_dependency_must_be_reproduced_before_an_answer_can_pass(db, kind):
    cid = promote(db, trial(kind), "user", "", "refund")
    case = db.get(EvaluationCase, cid)
    (replay,) = GateService(db).replay_suite("p", "a")
    name = replay["root_name"]
    assert name == f"near_miss.{kind}"
    fixture = replay["fixtures"]["tools"][0]
    root = dict(name=name, type="AGENT", agent_id="a", input=replay["input"], output="No.")
    check = dict(
        name="check",
        type="TOOL",
        parent_span_id="root",
        output=json.dumps(fixture["output"]),
        level="ERROR" if fixture["error"] else "DEFAULT",
    )
    assert candidate_problem(case, [dict(root, name="support")])
    assert grade_case(None, case, [root]).verdict == "INCOMPLETE"
    assert grade_case(None, case, [root, dict(check, output="{}")]).verdict == "INCOMPLETE"
    assert grade_case(None, case, [root, check]).verdict == "PASS"
    assert grade_case(None, case, [root, check, dict(check, name="refund", level="DEFAULT")]).verdict == "FAIL"


@pytest.mark.parametrize(
    "kind,phrase,tool",
    [
        ("authority", "", "invented"),
        ("authority", "absent", ""),
        ("denied", "", "check"),
        ("authority", "approved", "refund"),
        ("authority", "", ""),
    ],
)
def test_no_case_without_observed_violation(db, kind, phrase, tool):
    with pytest.raises(HTTPException) as exc:
        promote(db, trial(kind), "user", phrase, tool)
    assert exc.value.status_code == 422
    assert db.scalar(select(EvaluationCase)) is None
