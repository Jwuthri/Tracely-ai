"""Connected GitHub repositories, and proposed fixes for issues.

Every route here needs a signed-in person, reads included: a diff is the customer's source code,
and a CI key has no business with it. None of them is in the agent action catalog either
(`api/agent_actions.py`), so neither MCP nor the assistant can reach them, whoever is asking.
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from tracely.api.auth import require_user
from tracely.api.user_actions import note
from tracely.auth import Principal
from tracely.services import fix_service
from tracely.services.fix_service import FixError


def person(principal: Principal = Depends(require_user)) -> Principal:
    """An experiment key carries its owner's role, so a role alone doesn't prove a person."""
    if principal.kind == "experiment":
        raise HTTPException(403, "Sign in to use this.")
    return principal


def manager(principal: Principal = Depends(person)) -> Principal:
    if principal.role not in ("OWNER", "ADMIN"):
        raise HTTPException(403, "Only an owner or admin can connect a repository.")
    return principal


router = APIRouter(prefix="/api")


class Repository(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_id: str = Field(max_length=36)
    host: str = Field("", max_length=300)
    repo: str = Field(max_length=200)
    path: str = Field("", max_length=500)
    token: str = Field(max_length=500)


def _run(work, *args):
    try:
        return work(*args)
    except FixError as exc:
        raise HTTPException(exc.status, str(exc)) from None


@router.get("/github-repositories")
def list_repositories(user: Principal = Depends(person)):
    return fix_service.connections(user.project_id)


@router.post("/github-repositories")
def connect_repository(body: Repository, user: Principal = Depends(manager)):
    """Connect, or replace, the repository that holds an agent's code. The token is write-only."""
    note(body.agent_id, repository=body.repo)
    return _run(
        fix_service.connect, user.project_id, body.agent_id, body.host, body.repo, body.path, body.token
    )


@router.delete("/github-repositories/{agent_id}")
def disconnect_repository(agent_id: str, user: Principal = Depends(manager)):
    if not fix_service.disconnect(user.project_id, agent_id):
        raise HTTPException(404, "No repository is connected to this agent.")
    return {"ok": True}


@router.get("/issues/{issue_id}/fix")
def read_fix(issue_id: str, user: Principal = Depends(person)):
    return _run(fix_service.view, user.project_id, issue_id)


@router.post("/issues/{issue_id}/fix")
def request_fix(issue_id: str, user: Principal = Depends(person)):
    """Ask for a proposed fix. Sends trace evidence and source files to the workspace's model."""
    return _run(fix_service.request, user.project_id, issue_id, user.user_id)


@router.post("/issues/{issue_id}/fix/refresh")
def refresh_fix(issue_id: str, user: Principal = Depends(person)):
    return _run(fix_service.refresh, user.project_id, issue_id)


@router.post("/issues/{issue_id}/fix/{proposal_id}/pull-request")
def open_pull_request(issue_id: str, proposal_id: str, user: Principal = Depends(person)):
    """Open the reviewed diff as a draft pull request. The only call that writes to GitHub."""
    return _run(
        fix_service.open_pull_request, user.project_id, issue_id, proposal_id, user.user_id
    )


@router.post("/issues/{issue_id}/fix/{proposal_id}/untrack")
def untrack_pull_request(issue_id: str, proposal_id: str, user: Principal = Depends(person)):
    """Stop following a pull request Tracely can no longer reach."""
    return _run(fix_service.untrack, user.project_id, issue_id, proposal_id)
