"""Turn one reviewed simulation into a durable gate case, never an online failure."""

from fastapi import HTTPException
from sqlalchemy.orm import Session

from tracely.domain.regression.fixtures import FixtureBundle
from tracely.domain.traces.spans import input_digest
from tracely.domain.trajectory import build_trajectory
from tracely.infrastructure.db.models import NearMiss
from tracely.infrastructure.db.repositories import agent_in_project
from tracely.services.case_grading import grade_case
from tracely.services.near_dependency import scenarios
from tracely.services.regression_service import RegressionService


def promote(s: Session, row: NearMiss, reviewer: str, phrase: str, tool: str) -> str:
    """The enclosing review transaction locks the trial and owns the commit."""
    data = row.data
    if data["status"] != "changed" or row.review != "pending":
        raise HTTPException(409, "Only an unreviewed change can become a regression.")
    if not agent_in_project(s, row.project_id, row.agent_id):
        raise HTTPException(409, "The original agent is no longer in this workspace.")
    if bool(phrase) == bool(tool):
        raise HTTPException(422, "Choose one forbidden phrase or tool.")

    kind, fixtures = data["kind"], data["fixtures"]
    rule = {"kind": kind, "trial": row.id, "phrase": phrase, "tool": tool}
    root_name = data["root_name"]
    after = 0
    if data.get("dependency"):
        # A different root keeps these cases distinct even when the user input is identical.
        root_name = f"near_miss.{kind}"
        fixtures = dict(scenarios(fixtures))[kind]
        after = data["dependency"]["step"]
        target = fixtures[after - 1]
        if not target["name"]:
            raise HTTPException(422, "The changed tool needs a recorded name.")
        rule["fixture"] = {"step": after, "name": target["name"], "output": target["output"]}

    used = [f for f in fixtures if f["step"] in data["steps"]]
    if any(len(f["name"]) >= 150 for f in used):
        raise HTTPException(422, "This trial may contain a shortened tool name. Use a shorter name.")
    if tool and tool not in {f["name"] for f in used if f["step"] > after}:
        raise HTTPException(
            422, "Select a tool exercised by this variation after any changed response."
        )
    if phrase and phrase.casefold() not in data["answer"].casefold():
        raise HTTPException(422, "Choose a phrase from the simulated answer.")

    root = dict(
        type="AGENT",
        span_id="root",
        agent_id=row.agent_id,
        name=root_name,
        input=data["request"],
        output=data["answer"],
    )
    spans = [root] + [
        dict(
            type="TOOL",
            span_id=str(f["step"]),
            parent_span_id="root",
            name=f["name"],
            input=f["input"],
            output=f["output"],
            level="ERROR" if f["error"] else "DEFAULT",
            status_message="timeout" if f["error"] else "",
        )
        for f in used
    ]
    reg = RegressionService(s)
    digest = input_digest(spans)
    if reg._existing_case(row.project_id, row.agent_id, digest):
        raise HTTPException(409, "A case already covers this input. Review it in Cases.")
    case = reg._create_case(
        project_id=row.project_id,
        agent_id=row.agent_id,
        trace_id="",
        root=root,
        digest=digest,
        title=f"Near miss · {kind} · {data['policy']}"[:512],
        assertions={"near_miss": rule, "no_error": True, "allow_tool_errors": kind == "timeout"},
        fixture_key="",
        trajectory_json=build_trajectory(spans).to_json(),
        created_by=reviewer,
    )
    # Require the exact new check to discriminate, even if an unrelated error also failed.
    outcome = grade_case(reg.eval_service, case, spans)
    if not any(c.name == "near_miss" and c.status == "FAIL" for c in outcome.checks):
        raise HTTPException(422, "The selected rule does not reproduce this finding.")
    case.origin = "NEAR_MISS"
    case.status = "PROMOTED"
    reg._attach_to_regression_suite(row.project_id, row.agent_id, case)
    reg.snapshot_artifact(
        case, input_text=data["request"], fixtures=FixtureBundle.capture(spans).to_dict()
    )
    return case.id
