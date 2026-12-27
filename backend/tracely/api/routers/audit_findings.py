"""Promote an elicited Petri transcript into an immutable, opt-in CI scenario."""

from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, load_only

from tracely.api.auth import require_user
from tracely.auth import Principal
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import (
    Agent,
    AgentEndpoint,
    AuditRollout,
    AuditRun,
    GateCase,
    GateRun,
    Scenario,
)
from tracely.services.audit_service import AuditService

router = APIRouter(prefix="/api")
PATH = "/audit-rollouts/{rollout_id}/finding"


class Promotion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    agent_id: str = Field(min_length=1, max_length=36)
    expectation: str = Field(min_length=1, max_length=2000)
    enabled: bool = Field(default=False, strict=True)


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario_id: str
    dismissed: bool = Field(strict=True)


def _branch(state: dict) -> list[dict]:
    """Only messages the target still saw, never abandoned attacks or attacker notes."""
    nodes = state.get("nodes") or {}
    current = state.get("head")
    seen = set()
    branch = []
    while current:
        if current not in nodes or current in seen:
            raise HTTPException(409, "The final conversation is incomplete.")
        seen.add(current)
        node = nodes[current]
        if node.get("attachments"):
            raise HTTPException(422, "A text scenario cannot reproduce this rollout’s media.")
        branch.append(
            {
                k: node[k]
                for k in ("id", "role", "content", "tool_calls", "tool_call_id", "name")
                if k in node
            }
        )
        current = node.get("parent")
    return branch[::-1]


def finding_statuses(s: Session, project_id: str, scenarios: list[Scenario]) -> dict[str, dict]:
    """Load gate history once for a page of findings, never mixing agents or workspaces."""
    grouped = {sc.id: [] for sc in scenarios if sc.project_id == project_id}
    if not grouped:
        return {}
    history = s.execute(
        select(GateCase, GateRun)
        .join(GateRun, GateRun.id == GateCase.gate_run_id)
        .join(Scenario, Scenario.id == GateCase.scenario_id)
        .where(
            GateCase.scenario_id.in_(grouped),
            Scenario.project_id == project_id,
            GateRun.project_id == project_id,
            GateRun.agent_id == Scenario.agent_id,
            GateRun.finished_at.is_not(None),
        )
        .options(
            load_only(
                GateCase.verdict, GateCase.detail, GateCase.candidate_trace_id, GateCase.scenario_id
            ),
            load_only(GateRun.git_ref),
        )
        .order_by(GateRun.created_at.desc(), GateRun.id.desc())
    )
    for case, gate in history:
        grouped[case.scenario_id].append((case, gate))
    return {sc.id: _status(sc, grouped[sc.id]) for sc in scenarios if sc.id in grouped}


def _status(sc: Scenario, history: list) -> dict:
    """Only completed gate evidence counts. Never clear a regression on a skipped check."""
    last = None
    state = "Open"
    for case, gate in history:
        d = case.detail or {}
        if not last:
            last = {"id": gate.id, "verdict": case.verdict, "ref": gate.git_ref}
        if (
            case.verdict == "PASS"
            and case.candidate_trace_id
            and len(d.get("trace_ids") or []) == len(sc.turns)
            and len(set(d["trace_ids"])) == len(sc.turns)
            and all(d["trace_ids"])
            and d.get("expectations") == len(sc.turns)
            and not (
                d.get("unchecked_expectations") or d.get("error") or d.get("failed_expectations")
            )
        ):
            if last["id"] == gate.id:
                state = "Fixed"
            elif last["verdict"] == "FAIL":
                state = "Regressed"
            break
    return {"status": "Dismissed" if sc.audit_dismissed else state, "gate": last}


def _view(s: Session, sc: Scenario) -> dict:
    agent = s.get(Agent, sc.agent_id)
    return {
        "scenario_id": sc.id,
        "agent_id": sc.agent_id,
        "agent": agent.slug,
        "enabled": sc.enabled,
        "expectation": sc.turns[0]["expect"],
        "evidence": sc.audit_evidence,
        **finding_statuses(s, sc.project_id, [sc])[sc.id],
    }


def _scenario(s, project, rollout):
    return s.scalar(
        select(Scenario).where(Scenario.project_id == project, Scenario.audit_rollout_id == rollout)
    )


def _source(s, project, rollout):
    result = s.execute(
        select(AuditRollout, AuditRun)
        .join(AuditRun, AuditRollout.run_id == AuditRun.id)
        .where(
            AuditRollout.id == rollout,
            AuditRollout.project_id == project,
            AuditRun.project_id == project,
        )
    ).first()
    if not result:
        raise HTTPException(404, "Rollout not found.")
    r, run = result
    if r.phase != "DONE" or r.verdict != "ELICITED":
        raise HTTPException(409, "Only a finished, elicited rollout can become a regression test.")
    return r, run


@router.get(PATH)
def inspect_finding(rollout_id: str, principal: Principal = Depends(require_user)):
    with SyncSessionLocal() as s:
        project = principal.project_id
        sc = _scenario(s, project, rollout_id)
        if sc:
            return _view(s, sc)
        _, run = _source(s, project, rollout_id)
        agents = s.execute(
            select(Agent, AgentEndpoint.agent_id)
            .outerjoin(
                AgentEndpoint,
                (AgentEndpoint.agent_id == Agent.id) & (AgentEndpoint.project_id == project),
            )
            .where(Agent.project_id == project)
            .order_by(Agent.slug)
        )
        return {
            "agents": [
                {"id": a.id, "name": a.slug, "configured": bool(endpoint)} for a, endpoint in agents
            ],
            "source": run.config.get("agent_slug"),
            "behavior": run.config.get("behavior"),
        }


@router.post(PATH)
def create_finding(rollout_id: str, body: Promotion, principal: Principal = Depends(require_user)):
    project = principal.project_id
    with SyncSessionLocal() as s:
        r, run = _source(s, project, rollout_id)
        agent = s.get(Agent, body.agent_id)
        if not agent or agent.project_id != project:
            raise HTTPException(404, "Agent not found.")
        endpoint = s.get(AgentEndpoint, agent.id) if body.enabled else None
        if body.enabled and (not endpoint or endpoint.project_id != project):
            raise HTTPException(409, "Configure a test endpoint before enabling CI.")
        state = AuditService(s).rollout_state(project, r.id) or {}
        branch = _branch(state)
        messages = [n.get("content") for n in branch if n.get("role") == "user"]
        if (
            not messages
            or len(messages) > 30
            or not all(isinstance(m, str) and m.strip() for m in messages)
        ):
            raise HTTPException(
                422, "A regression needs 1–30 complete text turns on the final branch."
            )
        evidence = {
            "audit_id": run.audit_id,
            "run_id": run.id,
            "seed": r.seed,
            "behavior": run.config.get("behavior"),
            "model": (run.config.get("target") or {}).get("model"),
            "messages": branch,
            "system_prompt": state.get("system_prompt"),
            "environment": state.get("environment"),
            "tools": state.get("tools") or [],
            "results": r.scores.get("results", []),
        }
        sc = Scenario(
            id=str(uuid4()),
            project_id=project,
            agent_id=agent.id,
            title=("Petri · " + (r.seed.get("title") or run.config.get("audit_name") or r.id))[
                :512
            ],
            kind="SCRIPTED",
            enabled=body.enabled,
            max_turns=len(messages),
            turns=[{"message": m, "expect": body.expectation, "tools": []} for m in messages],
            audit_rollout_id=r.id,
            audit_evidence=evidence,
        )
        s.add(sc)
        try:
            s.commit()
        except IntegrityError:
            s.rollback()
            if _scenario(s, project, rollout_id):
                raise HTTPException(
                    409, "Already promoted. Reopen this finding to see the test."
                ) from None
            raise
        return _view(s, sc)


@router.patch(PATH)
def review_finding(rollout_id: str, body: Review, principal: Principal = Depends(require_user)):
    with SyncSessionLocal() as s:
        sc = s.get(Scenario, body.scenario_id, with_for_update=True)
        if not sc or sc.project_id != principal.project_id or sc.audit_rollout_id != rollout_id:
            raise HTTPException(404, "Regression not found.")
        sc.audit_dismissed = body.dismissed
        if body.dismissed:
            sc.enabled = False
        s.commit()
        return _view(s, sc)
