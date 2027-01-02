"""Recording an action must not take a second pooled connection.

FastAPI keeps the request's session open until the response is sent. An entry written through
another session made each request need two connections at once, so a handful of concurrent logins
(failed ones too, from anyone) each held one and waited for a second until the pool timed out.
`conftest`'s `StaticPool` shares one connection and hides that, so this file uses a pool of ONE.
"""

from __future__ import annotations

import asyncio
import time

import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import AsyncAdaptedQueuePool

from tracely.auth.tokens import issue_session
from tracely.infrastructure.db import models
from tracely.infrastructure.db.base import Base

POOL_TIMEOUT = 2


@pytest_asyncio.fixture
async def engine(tmp_path):
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/pool.db",
        poolclass=AsyncAdaptedQueuePool,
        pool_size=1,
        max_overflow=0,
        pool_timeout=POOL_TIMEOUT,
    )
    async with eng.begin() as conn:
        # pgvector's column has no SQLite type.
        tables = [t for t in Base.metadata.sorted_tables if t.name != "failure_embeddings"]
        await conn.run_sync(Base.metadata.create_all, tables=tables)
    yield eng
    await eng.dispose()


async def _actions(session) -> list[str]:
    rows = list(
        await session.scalars(select(models.UserAction.action).order_by(models.UserAction.id))
    )
    await session.close()
    return rows


async def test_concurrent_logins_do_not_starve_the_pool(client, make_workspace, session):
    await make_workspace("ws", "tk_a", "o@x.test", password="right-password")
    await session.close()

    async def login(password: str) -> int:
        r = await client.post("/auth/login", json={"email": "o@x.test", "password": password})
        return r.status_code

    started = time.monotonic()
    codes = await asyncio.gather(*(login(p) for p in ["right-password", "wrong-password"] * 5))
    assert time.monotonic() - started < POOL_TIMEOUT * 5, "logins waited for each other"
    assert sorted(codes) == [200] * 5 + [401] * 5
    assert sorted(await _actions(session)) == ["sign_in"] * 5 + ["sign_in_failed"] * 5


async def test_every_way_of_recording_fits_in_one_connection(client, make_workspace, session):
    _, owner, _ = await make_workspace("ws", "tk_a", "o@x.test", password="long-enough-1")
    who = {"Authorization": f"Bearer {issue_session(owner.id)}"}
    await session.close()

    async def ok(method: str, path: str, **kw) -> dict:
        r = await client.request(method, path, **kw)
        assert r.status_code == 200, (path, r.text)
        return r.json()

    key = await ok("POST", "/api/ingest-keys", json={"name": "CI"}, headers=who)
    await ok("DELETE", f"/api/ingest-keys/{key['id']}", headers=who)
    invite = {"email": "new@x.test", "role": "MEMBER"}
    made = await ok("POST", "/auth/invitations", json=invite, headers=who)
    joined = {"token": made["token"], "password": "long-enough-1"}
    member = await ok("POST", "/auth/invitations/accept", json=joined)
    # Already accepted, so this only reads: no commit hands the connection back before the entry.
    await ok("DELETE", f"/auth/invitations/{made['id']}", headers=who)
    await ok("DELETE", f"/auth/members/{member['user_id']}", headers=who)
    change = {"current_password": "long-enough-1", "new_password": "long-enough-2"}
    await ok("POST", "/auth/change-password", json=change, headers=who)
    assert await _actions(session) == [
        "create_ingest_key",
        "revoke_ingest_key",
        "create_invitation",
        "accept_invitation",
        "revoke_invitation",
        "remove_member",
        "change_password",
    ]
