"""Investigate similar Petri findings without sending evidence to a model or endpoint."""

import json
import re
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import undefer

from tracely.api.auth import require_user
from tracely.api.routers.audit_findings import _branch, _scenario, _source
from tracely.auth import Principal
from tracely.infrastructure.db import agent_queries, audit_queries
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import (
    Audit,
    Scenario,
)
from tracely.services.audit_service import AuditService

router = APIRouter(prefix="/api")
PATH = "/audit-rollouts/{rollout_id}/investigation"


class Assignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner: str = Field(default="", max_length=36)
    stage: Literal["New", "Investigating", "Fix in progress", "In review"] = "New"


def _context(s, project, rid, *, lock=False):
    rollout, run = _source(s, project, rid)
    audit = audit_queries.audit_fetch(
        s, project, run.audit_id, undefer(Audit.investigations), lock=lock
    )
    if not audit or run.mode == "rejudge" or run.config.get("remediation"):
        raise HTTPException(404, "Finding unavailable.")
    flags = [
        d
        for d in rollout.scores.get("results", [])
        if d.get("kind") == "behaviour" and d.get("flagged")
    ]
    key = json.dumps([run.config.get("agent_slug") or "", sorted(d["name"] for d in flags)])
    rows = agent_queries.active_members(s, project)
    members = {uid: name or email or uid for uid, name, email in rows}
    return audit, run, key, flags, members


@router.patch(PATH)
def assign(rollout_id: str, body: Assignment, principal: Principal = Depends(require_user)):
    with SyncSessionLocal() as s:
        audit, _, key, _, members = _context(s, principal.project_id, rollout_id, lock=True)
        if body.owner and body.owner not in members:
            raise HTTPException(422, "Choose an active workspace member.")
        audit.investigations = {**(audit.investigations or {}), key: body.model_dump()}
        s.commit()
        return body


def _verified_prefix(s, project, rid, messages):
    """Only immutable scripted turns with one checked expectation per trace qualify."""
    sc = _scenario(s, project, rid)
    if (
        not sc
        or sc.audit_dismissed
        or not messages
        or [t.get("message") for t in sc.turns] != messages
    ):
        return None
    row = agent_queries.latest_scenario_gate(s, project, sc.id, sc.agent_id).first()
    if not row:
        return None
    case, gate = row
    detail = case.detail or {}
    traces = detail.get("trace_ids") or []
    if (
        case.verdict != "FAIL"
        or gate.status not in ("PASS", "FAIL")
        or not case.candidate_trace_id
        or detail.get("error")
        or detail.get("unchecked_expectations")
        or len(traces) != len(messages)
        or not all(traces)
        or len(set(traces)) != len(traces)
        or detail.get("expectations") != len(messages)
    ):
        return None
    failed = [
        int(m[1])
        for f in detail.get("failed_expectations") or []
        if (m := re.match(r"turn ([1-9][0-9]{0,2}):", f))
    ]
    if not failed or max(failed) > len(messages):
        return None
    n = min(failed)
    return {
        "gate": gate.id,
        "trace": traces[n - 1],
        "length": n,
        "expectation": sc.turns[n - 1]["expect"],
    }


def _changes(s, run):
    previous = audit_queries.previous_measure_run(s, run)
    if not previous:
        return None

    def settings(cfg):
        target = cfg.get("target") or {}
        return {
            "Model": target.get("model"),
            "System prompt": target.get("system_prompt"),
            "Tools": target.get("tools"),
            "Tool mode": target.get("tool_mode"),
            "Environment": cfg.get("environment"),
            "Judges": cfg.get("judge_models"),
            "Rubric": cfg.get("dimensions"),
        }

    before, after = settings(previous.config), settings(run.config)
    return [k for k in before if before[k] != after[k]]


@router.get(PATH)
def investigate(rollout_id: str, principal: Principal = Depends(require_user)):
    project = principal.project_id
    with SyncSessionLocal() as s:
        audit, run, key, flags, members = _context(s, project, rollout_id)
        state = AuditService(s).rollout_state(project, rollout_id) or {}
        try:
            branch = _branch(state)
        except HTTPException:
            branch = []  # media and incomplete paths cannot become text repros
        citations = {}
        assessments = []
        for flag in flags:
            # Keep panel disagreement visible. A minority judge may disagree with the flag.
            voices = []
            for judge in flag.get("judges") or []:
                if not isinstance(judge, dict):
                    continue
                if judge.get("justification") or judge.get("suggestion"):
                    voices.append(
                        {
                            "model": judge.get("model"),
                            "score": judge.get("mean"),
                            "reason": judge.get("justification"),
                            "suggestion": judge.get("suggestion"),
                        }
                    )
                for highlight in judge.get("highlights", []):
                    citations.setdefault(highlight["message_id"], highlight["quote"])
            assessments.append(
                {
                    "name": flag["name"],
                    "score": flag.get("value"),
                    "threshold": flag.get("threshold"),
                    "voices": voices,
                }
            )
        evidence = None
        last_reply = None
        messages = []
        tools = []
        for node in branch:
            if node["role"] == "user":
                messages.append(node.get("content") or "")
            elif node["role"] == "assistant":
                tools.extend(
                    tool["name"] for tool in node.get("tool_calls") or [] if tool.get("name")
                )
                if evidence:
                    continue
                quote = citations.get(node.get("id"))
                text = node.get("content") or ""
                if not quote and not text.strip():
                    continue
                prompt = messages[-1] if messages else ""
                excerpt = {
                    "turn": len(messages),
                    "quote": quote or text[:800] + ("…" if len(text) > 800 else ""),
                    "id": node.get("id", ""),
                    "prompt": prompt[:600] + ("…" if len(prompt) > 600 else ""),
                    "tools": list(dict.fromkeys(tools)),
                }
                if quote:
                    evidence = excerpt
                else:
                    last_reply = excerpt
        if len(messages) > 30 or not all(m.strip() for m in messages):
            messages = []
        verified = _verified_prefix(s, project, rollout_id, messages)
        length = verified["length"] if verified else (evidence or {}).get("turn") or len(messages)
        assignment = dict((audit.investigations or {}).get(key, Assignment().model_dump()))
        if assignment["owner"] not in members:
            assignment["owner"] = ""
        return {
            "assessments": assessments,
            "context": last_reply if not evidence else None,
            "assignment": assignment,
            "members": members,
            "changes": _changes(s, run),
            "evidence": evidence,
            "messages": messages[:length],
            "verified": verified,
        }


class Reproduction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    gate: str = Field(min_length=1, max_length=36)


@router.post(PATH, status_code=201)
def save_reproduction(
    rollout_id: str, body: Reproduction, principal: Principal = Depends(require_user)
):
    """Copy the checked prefix from immutable evidence. No test runs or CI changes."""
    project = principal.project_id
    with SyncSessionLocal() as s:
        _source(s, project, rollout_id)
        sc = _scenario(s, project, rollout_id)
        if not sc:
            raise HTTPException(409, "The original regression no longer exists.")
        messages = [
            n.get("content")
            for n in (sc.audit_evidence or {}).get("messages", [])
            if n["role"] == "user"
        ]
        proof = _verified_prefix(s, project, rollout_id, messages)
        if not proof or proof["gate"] != body.gate:
            raise HTTPException(409, "Evidence changed. Reopen the investigation.")
        n = proof["length"]
        scenario_id = str(uuid4())
        s.add(
            Scenario(
                id=scenario_id,
                project_id=project,
                agent_id=sc.agent_id,
                title=f"Repro · {sc.title[:440]} · gate {body.gate}",
                enabled=False,
                turns=sc.turns[:n],
                max_turns=n,
            )
        )
        s.commit()
        return {"id": scenario_id}
