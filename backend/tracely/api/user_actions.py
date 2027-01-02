"""Record who did what, for the log under Settings → Team.

A middleware, not a call in each route, so a new route is covered the day it is written: any
successful write behind `require_role`/`require_user` is recorded, and so is any DELETE. `EXTRA`
adds writes an ingest key may also make. `SKIP` leaves out the ones that change nothing.

The entry is written before the response starts, so nobody is told "done" about an action the log
never tried to record. If the write fails the action still stands (it already happened) and the
entry goes to the server log instead. A route that destroys something and then has more to do calls
`record_now()` in between, or a failure in the rest would leave the loss unrecorded.

Entries go through the request's OWN session, closed first. FastAPI keeps it open until the
response is sent, so a second session here means two pooled connections per request: enough
requests at once each hold one and wait for another, and the whole API stops.

Never record a request body. It holds secrets, prompts and trace content. A route adds what is safe
to keep with `note()`.
"""

from __future__ import annotations

from contextvars import ContextVar

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from tracely.infrastructure.db import user_actions as store

log = structlog.get_logger()

# One dict per request, mutated in place: a sync route runs in a threadpool on a COPY of the
# context, so setting the variable there would be lost.
_current: ContextVar[dict | None] = ContextVar("user_action", default=None)

# The names below are "<router module>.<function>". An entry stores area and action the same way.
EXTRA = frozenset(
    """
auth.create_organization auth.remove_member
evaluators.create_evaluator evaluators.update_evaluator
scenarios.create_scenario scenarios.import_scenario
cases.promote clusters.promote_cluster clusters.ignore_cluster
share.create_share share.revoke_share
""".split()
)
SKIP = frozenset(
    """
ingestion.check_connection admin.check_llm_key
audits.preview_pairs experiments.preview_import experiments.append
evaluators.evaluator_playground intelligent_adaptive.generate policy_studio.extract
twins.compare causes.compare memory_lab.compare memory_tests.simulate near_misses.scan
shadow.preview dashboards.query_metrics evaluators.test_code_evaluator
prompts.estimate_grid fixes.refresh_fix agent_team.run remediation_lab.draft
model_providers.connect
desktop.desktop assistant.voice_session assistant.delete_chat
""".split()
)
RENAME = {
    "admin": "workspace",
    "auth": "access",
    "experiments.issue": "keys.create_experiment_key",
    "experiments.revoke": "keys.revoke_experiment_key",
    "ingest_keys.create": "keys.create_ingest_key",
    "ingest_keys.revoke": "keys.revoke_ingest_key",
    "model_providers.callback": "keys.connect_chatgpt",
    "model_providers.disconnect": "keys.disconnect_chatgpt",
}


def note(target: str | None = None, **detail) -> None:
    """Name what the current request acts on. Only names, ids, roles and counts: never a secret, a
    full URL, a prompt or anything from a trace."""
    current = _current.get()
    if current is None:
        return
    if target is not None:
        current["target"] = target
    current.setdefault("detail", {}).update(detail)


def identify(principal, session: AsyncSession) -> None:
    if (current := _current.get()) is not None:
        current["principal"] = principal
        current["session"] = session


def role_checked() -> None:
    if (current := _current.get()) is not None:
        current["guarded"] = True


async def record_now(
    action: str | None = None,
    *,
    target: str | None = None,
    project_id: str | None = None,
    **detail,
) -> None:
    """Write the entry here instead of when the response starts: call it right after the step that
    cannot be undone. With `action` it is an extra entry, and the request still gets its own."""
    current = _current.get()
    if current is None:
        return
    if action is None:
        note(target, **detail)
        await _record(current)
        current["recorded"] = True
    else:
        extra = {**current, "target": target, "detail": detail}
        await _record(extra, action=action, project_id=project_id)


async def record_sign_in(
    session: AsyncSession,
    user_id: str,
    email: str,
    action: str,
    organization_id: str | None = None,
) -> None:
    """Sign-ins and password changes: no principal yet, or one that spans organizations. Takes the
    request's session and leaves it closed, which is reusable; the caller must have committed."""
    try:
        await session.close()
        await store.append_for_user(
            session,
            user_id,
            organization_id=organization_id,
            actor=email,
            actor_kind="local",
            area="access",
            action=action,
            target="",
            detail={},
        )
    except Exception as exc:  # noqa: BLE001
        log.error("user_action_not_recorded", action=action, actor_id=user_id, error=str(exc))
    finally:
        await session.close()


async def _record(
    current: dict, *, action: str | None = None, project_id: str | None = None
) -> None:
    scope = current["scope"]
    principal = current.get("principal")
    endpoint = scope.get("endpoint")
    if principal is None or endpoint is None:
        return
    name = f"{endpoint.__module__.rsplit('.', 1)[-1]}.{endpoint.__name__}"
    if name in SKIP:
        return
    if not (current.get("guarded") or scope["method"] == "DELETE" or name in EXTRA):
        return
    area, default = RENAME.get(name, name).split(".")
    action = action or default
    project_id = project_id or principal.project_id
    session = current["session"]
    target = current.get("target")
    if target is None:
        target = " / ".join(str(v) for v in scope.get("path_params", {}).values())
    try:
        await session.close()
        await store.append(
            session,
            organization_id=principal.organization_id,
            project_id=project_id,
            actor_id=principal.user_id or principal.key_id,
            actor=principal.key_name if not principal.user_id else None,
            actor_kind=principal.kind,
            area=RENAME.get(area, area),
            action=action,
            target=target[:300],
            detail=current.get("detail", {}),
        )
    except Exception as exc:  # noqa: BLE001
        log.error(
            "user_action_not_recorded",
            action=f"{area}.{action}",
            target=target[:300],
            actor_id=principal.user_id or principal.key_id,
            project_id=project_id,
            error=str(exc),
        )
    finally:
        await session.close()


class UserActionMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            return await self.app(scope, receive, send)
        current: dict = {"scope": scope}

        async def recording(message) -> None:
            done = message["type"] == "http.response.start" and message["status"] < 400
            if done and not current.get("recorded"):
                await _record(current)
            await send(message)

        token = _current.set(current)
        try:
            await self.app(scope, receive, recording)
        finally:
            _current.reset(token)
