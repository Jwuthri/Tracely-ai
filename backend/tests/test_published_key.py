"""`tracely_dev_key` is printed in the docs, so it may only ever open a deployment with no login.

The hole this closes: compose sets TRACELY_ENV=docker, so the prod-only guards never ran. A stack
started in dev mode and then switched to AUTH_MODE=local kept the key, and the first person to
register was handed the workspace it opens.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker as sync_sessionmaker
from structlog.testing import capture_logs

from tracely.api import main
from tracely.api.internal_client import api_call
from tracely.auth import ingest_keys
from tracely.config import settings
from tracely.infrastructure.db import models
from tracely.services import seeding_service

PUBLISHED = "tracely_dev_key"
OWNER = {"email": "owner@x.test", "password": "hunter2-pw"}


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _seed(session, *keys: str) -> str:
    project = models.Project(id=str(uuid4()), slug="default", name="Default", source="local")
    session.add(project)
    await session.flush()
    session.add_all(
        models.IngestKey(id=str(uuid4()), project_id=project.id, key=k) for k in keys
    )
    await session.commit()
    return project.id


async def _keys(sessionmaker) -> list[str]:
    async with sessionmaker() as s:
        return list((await s.execute(select(models.IngestKey.key))).scalars())


@pytest.mark.parametrize("env", ["docker", "dev", "prod"])
@pytest.mark.parametrize("mode", ["local", "clerk"])
async def test_refused_everywhere_once_login_is_on(client, session, monkeypatch, mode, env):
    await _seed(session, PUBLISHED)
    monkeypatch.setattr(settings, "auth_mode", mode)
    monkeypatch.setattr(settings, "tracely_env", env)

    for headers in (_bearer(PUBLISHED), {"x-tracely-key": PUBLISHED}):
        for method, path in (("GET", "/auth/me"), ("GET", "/api/traces"), ("POST", "/v1/traces")):
            with capture_logs() as logs:
                r = await client.request(method, path, headers=headers)
            assert r.status_code == 401, (path, r.text)
            assert "Settings → API keys" in r.json()["detail"]
            assert any(e["event"] == "published_key_refused" for e in logs)
    # What the MCP server and the in-app assistant go through.
    with pytest.raises(ValueError, match="401"):
        await api_call(_bearer(PUBLISHED), "GET", "/api/traces")


async def test_still_works_in_dev_mode(client, session, sessionmaker, monkeypatch):
    project_id = await _seed(session, PUBLISHED)
    monkeypatch.setattr(settings, "auth_mode", "dev")
    monkeypatch.setattr(main, "AsyncSessionLocal", sessionmaker)
    await main._retire_published_key()
    r = await client.get("/auth/me", headers=_bearer(PUBLISHED))
    assert r.status_code == 200 and r.json()["project_id"] == project_id


async def test_first_registration_deletes_it(client, session, sessionmaker):
    project_id = await _seed(session, PUBLISHED)
    r = await client.post("/auth/register", json=OWNER)
    owner = _bearer(r.json()["token"])
    me = (await client.get("/auth/me", headers=owner)).json()

    assert me["project_id"] == project_id, "the seeded project must still be adopted"
    assert await _keys(sessionmaker) == []
    # The owner makes their own, and it opens the same workspace.
    made = (await client.post("/api/ingest-keys", json={"name": "ci"}, headers=owner)).json()
    r = await client.get("/auth/me", headers=_bearer(made["key"]))
    assert r.status_code == 200 and r.json()["project_id"] == project_id


@pytest.mark.parametrize("hashed", [False, True])
async def test_startup_deletes_it_and_nothing_else(session, sessionmaker, monkeypatch, hashed):
    """`hashed`: as migration 0082, or dev mode since, stores it."""
    project_id = await _seed(session, "tk_mine", *([] if hashed else [PUBLISHED]))
    if hashed:
        session.add(ingest_keys.build(project_id, "Development", raw=PUBLISHED)[0])
        await session.commit()
    monkeypatch.setattr(main, "AsyncSessionLocal", sessionmaker)

    with capture_logs() as logs:
        await main._retire_published_key()
    assert await _keys(sessionmaker) == ["tk_mine"]
    assert [e["event"] for e in logs] == ["published_key_removed"]

    with capture_logs() as logs:
        await main._retire_published_key()  # the next boot
    assert await _keys(sessionmaker) == ["tk_mine"] and not logs


@pytest.mark.parametrize("mode,expected", [("dev", [PUBLISHED]), ("local", []), ("clerk", [])])
def test_seeding_creates_it_only_in_dev_mode(tmp_path, monkeypatch, mode, expected):
    eng = create_engine(f"sqlite:///{tmp_path}/seed.db")
    for model in (models.Project, models.IngestKey, models.Evaluator):
        model.__table__.create(eng)
    maker = sync_sessionmaker(eng)
    monkeypatch.setattr(seeding_service, "SyncSessionLocal", maker)
    monkeypatch.setattr(settings, "auth_mode", mode)
    monkeypatch.setattr(seeding_service.settings, "auth_mode", mode)

    seeding_service.main()

    with maker() as s:
        stored = s.execute(select(models.IngestKey)).scalars().all()
        assert [k.digest for k in stored] == [ingest_keys.digest(k) for k in expected]
        assert all(k.key is None for k in stored), "stored hashed, like any other"
    eng.dispose()


async def test_a_rejected_key_is_not_sent_back(client, make_workspace):
    from tracely.auth import tokens

    _, user, _ = await make_workspace("ws", "tk", "o@x.test")
    headers = _bearer(tokens.issue_session(user.id, token_version=user.token_version or 0))
    secret = "sk-or-v1-" + "a1b2" * 60
    r = await client.put("/api/project/llm-key", json={"api_key": secret}, headers=headers)
    assert r.status_code == 422 and r.json()["detail"][0]["msg"] and "a1b2" not in r.text
