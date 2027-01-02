"""What a person reads before an audit messages a live agent. Starting one is `POST /audits/{id}/runs`."""

from fastapi import APIRouter, Depends, HTTPException, Request

from tracely.api.auth import get_project_id
from tracely.auth import Principal
from tracely.domain.audit import live
from tracely.domain.audit.config import normalize
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.services import audit_live

router = APIRouter(prefix="/api")


def person_confirmed(body: dict, principal: Principal, request: Request) -> bool:
    """Whether a person, in the app, confirmed that this run messages a live agent. Keys may not,
    delegated ones included, nor an assistant or MCP agent acting for someone: those re-enter the
    API in-process (`internal_client`), on a host no browser uses."""
    return (
        body.get("confirm_live") is True and principal.role is not None and principal.kind != "experiment"
        and request.url.hostname != "tracely.internal"
    )


@router.get("/audits/{audit_id}/live-target")
def live_target(audit_id: str, project_id: str = Depends(get_project_id)):
    """The registered endpoint's host (never its path, query or credentials) and the run's request
    cap. 404 for an audit that is not this project's or does not test a live agent."""
    with SyncSessionLocal() as s:
        audit = repo.audit_get(s, project_id, audit_id)
        if audit is None or not live.is_live(audit.config or {}):
            raise HTTPException(status_code=404, detail="this audit has no live target")
        cfg = normalize(audit.config)
        return {
            **audit_live.describe(s, project_id, audit.agent_slug),
            "max_requests": cfg["target"]["max_requests"], "max_turns": cfg["attacker"]["max_turns"],
            "min_turns": min(live.MIN_TURNS, cfg["attacker"]["max_turns"]),
            "reps": cfg["limits"]["reps"],
            "disabled": ["rewind", "system prompt", "tools", "tool results", "sandbox", "media", "retry"],
        }
