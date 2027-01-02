"""Expiring delegated credentials. Authorise matched route templates, never raw URL prefixes."""

import hashlib
import time

from sqlalchemy import select

from tracely.auth import AuthError, Principal
from tracely.infrastructure.db.models import ExperimentKey, OrgMembership, Project, User

READ = frozenset(
    """
safety-rules workflow-coverage datasets experiments campaigns consensus audits audit-runs audit-rollouts audit-inbox audit-intelligence audit-safety audit-frameworks
audit-schedules audit-demo release-comparison assurance intelligent-adaptive policy-studio
evaluators evaluations gates gate scenarios cases calibration monitors traces sessions
incidents clusters production-scenarios near-misses search stats releases prompts
""".split()
)
RUN = {
    "/api/audits/{audit_id}/runs",
    "/api/audit-runs/{run_id}/cancel",
    "/api/audit-runs/{run_id}/resume",
    "/api/audit-runs/{run_id}/retry-failed",
    "/api/audit-runs/{run_id}/rejudge",
    "/api/audit-rollouts/{rid}/remediation",
    "/api/evaluations/run",
    "/api/scenarios/{scenario_id}/run",
    "/api/gate",
    "/api/gate/simulate",
}
MANAGE = frozenset(
    "safety-rules workflow-coverage campaigns consensus audits audit-runs audit-rollouts audit-schedules evaluators scenarios cases monitors intelligent-adaptive policy-studio production-scenarios calibration".split()
)


def scope(method, path):
    if not path.startswith("/api/"):
        return None
    resource = path.split("/")[2]
    if method == "GET" and path in {"/api/sdk/operations", "/api/agent/actions"}:
        return "catalog"
    if method == "GET":
        return "read" if resource in READ else None
    if path == "/api/traces/{trace_id}/promote":
        return "manage"
    if resource in {"datasets", "experiments"}:
        return "publish"
    if method == "POST" and path in RUN:
        return "run"
    if resource in MANAGE:
        return "manage"
    return None


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


async def resolve_key(session, token, project, request):
    key = await session.scalar(select(ExperimentKey).where(ExperimentKey.digest == digest(token)))
    if not key or key.expires <= time.time():
        raise AuthError(401, "Invalid or expired experiment key.")
    if project and key.project_id != project:
        raise AuthError(403, "Key belongs to another workspace.")
    required = scope(request.method, request.scope["route"].path)
    if required != "catalog" and (not required or required not in key.scopes):
        raise AuthError(
            403,
            f"Requires {required} scope."
            if required
            else "Use a signed-in user for this operation.",
        )
    role = await session.scalar(
        select(OrgMembership.role)
        .join(Project, Project.organization_id == OrgMembership.organization_id)
        .join(User, User.id == OrgMembership.user_id)
        .where(
            Project.id == key.project_id,
            User.id == key.user_id,
            User.is_active.is_(True),
            User.token_version == key.token_version,
        )
    )
    if not role:
        raise AuthError(403, "Key owner no longer has access.")
    return Principal(project_id=key.project_id, user_id=key.user_id, role=role, kind="experiment")
