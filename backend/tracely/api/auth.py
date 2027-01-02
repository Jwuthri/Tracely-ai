"""FastAPI auth dependencies.

Resolves the project from an experiment key, an ingest key (SDK/CI), a local session JWT, or a
Clerk session JWT — via `tracely.auth.resolve_principal`, then exposes:

- `get_principal`  : the full Principal (project_id + optional user_id/role)
- `get_project_id` : just the project_id — the data routers depend on THIS (signature unchanged)
- `require_role`   : a dependency factory for admin-only endpoints
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from tracely.api import user_actions
from tracely.auth import AuthError, Principal, resolve_principal
from tracely.config import settings
from tracely.infrastructure.db.session import get_session


def _extract_token(authorization: str | None, x_tracely_key: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return x_tracely_key


async def get_principal(
    request: Request,
    authorization: str | None = Header(default=None),
    x_tracely_key: str | None = Header(default=None),
    x_tracely_project: str | None = Header(default=None),
    session: AsyncSession = Depends(get_session),
) -> Principal:
    token = _extract_token(authorization, x_tracely_key)
    if not token:
        raise HTTPException(status_code=401, detail="missing credentials")
    try:
        if token.startswith("tr_exp_"):
            from tracely.api.experiment_keys import resolve_key

            principal = await resolve_key(session, token, x_tracely_project, request)
        else:
            principal = await resolve_principal(
                token=token, x_project=x_tracely_project, session=session
            )
        user_actions.identify(principal, session)
        return principal
    except AuthError as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from None
    finally:
        # Hand the connection back NOW. FastAPI keeps this generator dependency open until the
        # response is sent, so without this every request pinned a Postgres connection for its
        # whole life — on top of the sync one the handler takes in the threadpool — and a page
        # of parallel fetches hit `too many clients already`. A closed session is reusable: the
        # /auth/* handlers that share this instance simply check out a fresh connection.
        await session.close()


async def get_project_id(principal: Principal = Depends(get_principal)) -> str:
    return principal.project_id


def require_role(
    *roles: str,
) -> Callable[..., Coroutine[Any, Any, Principal]]:
    async def _require(principal: Principal = Depends(get_principal)) -> Principal:
        if principal.role not in roles:
            raise HTTPException(status_code=403, detail="insufficient role")
        user_actions.role_checked()
        return principal

    return _require


# Any signed-in human — what an ingest key is NOT. Put on routes that destroy data or set secrets:
# the key lives in CI logs, `.env` files and MCP configs, and reading traces is all it is for.
# Use as a route dependency (`dependencies=[Depends(require_user)]`) so handlers keep taking
# `project_id` the ordinary way.
USER_ROLES = ("OWNER", "ADMIN", "MEMBER")
require_user = require_role(*USER_ROLES)


async def require_operator(principal: Principal = Depends(require_user)) -> Principal:
    """A person who runs this deployment, not just one of its customers: deployment-wide views
    (counts across every tenant) sit behind it. Named by `OPERATOR_USER_IDS`; with none named,
    nobody qualifies — except in dev mode, which has no human auth to check (and prod refuses
    to boot in it)."""
    if settings.auth_mode == "dev" or principal.user_id in settings.operator_ids:
        return principal
    raise HTTPException(status_code=403, detail="operators only (OPERATOR_USER_IDS)")
