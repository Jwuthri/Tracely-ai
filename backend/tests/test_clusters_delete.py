"""DELETE /api/clusters — multi-select cluster pruning.

Runs against the sync SQLite db the clusters router uses (same harness as the evaluators API
tests), so the repository delete (cluster + members, project-scoped) is exercised for real.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import sessionmaker

from tracely.infrastructure.db import models
from tracely.infrastructure.db.base import Base

_TABLES = [
    models.Project.__table__,
    models.IngestKey.__table__,
    models.User.__table__,
    models.Membership.__table__,
    models.Organization.__table__,
    models.OrgMembership.__table__,
    models.Invitation.__table__,
    models.Evaluator.__table__,
    models.Agent.__table__,
    models.FailureCluster.__table__,
    models.ClusterMember.__table__,
]


@pytest_asyncio.fixture
async def engine(tmp_path):
    eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/test.db")
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=_TABLES)
    yield eng
    await eng.dispose()


@pytest.fixture
def sync_db(tmp_path, monkeypatch, engine):
    sync_eng = create_engine(f"sqlite:///{tmp_path}/test.db")
    maker = sessionmaker(sync_eng)
    import tracely.api.routers.clusters as clusters_router
    import tracely.api.routers.evaluators as evaluators_router

    monkeypatch.setattr(clusters_router, "SyncSessionLocal", maker)
    monkeypatch.setattr(evaluators_router, "SyncSessionLocal", maker)  # workspace bootstrap
    yield maker
    sync_eng.dispose()


async def _owner_token(client) -> str:
    r = await client.post("/auth/register", json={"email": "o@x.test", "password": "hunter2-pw"})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _seed_cluster(maker, project_id: str, label: str) -> str:
    """One cluster with two members, under a (new) agent in `project_id`."""
    with maker() as s:
        agent = models.Agent(id=str(uuid4()), project_id=project_id, slug=f"agent-{uuid4().hex[:6]}")
        cl = models.FailureCluster(
            id=str(uuid4()), project_id=project_id, agent_id=agent.id,
            cluster_key=uuid4().hex[:16], label=label, count=2,
        )
        s.add_all([agent, cl])
        s.flush()
        s.add_all([models.ClusterMember(cluster_id=cl.id, trace_id=f"tr-{i}") for i in (1, 2)])
        s.commit()
        return cl.id


async def test_delete_clusters_removes_rows_and_members(client, sync_db):
    tok = await _owner_token(client)
    project_id = (await client.get("/auth/me", headers={"Authorization": f"Bearer {tok}"})).json()["project_id"]
    keep = _seed_cluster(sync_db, project_id, "keep me")
    drop = _seed_cluster(sync_db, project_id, "prune me")

    r = await client.request(
        "DELETE", "/api/clusters",
        headers={"Authorization": f"Bearer {tok}"},
        json={"cluster_ids": [drop, drop, ""]},  # duplicates/blanks are ignored
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 1}

    with sync_db() as s:
        assert [c.id for c in s.execute(select(models.FailureCluster)).scalars()] == [keep]
        assert list(s.execute(select(models.ClusterMember.cluster_id)).scalars()) == [keep, keep]


async def test_delete_clusters_is_project_scoped_and_idempotent(client, sync_db):
    tok = await _owner_token(client)
    other = _seed_cluster(sync_db, "some-other-project", "not yours")

    r = await client.request(
        "DELETE", "/api/clusters", headers={"Authorization": f"Bearer {tok}"}, json={"cluster_ids": [other]}
    )
    assert r.status_code == 200
    assert r.json() == {"deleted": 0}  # another project's cluster is invisible, not deleted

    empty = await client.request(
        "DELETE", "/api/clusters", headers={"Authorization": f"Bearer {tok}"}, json={"cluster_ids": []}
    )
    assert empty.status_code == 400

    with sync_db() as s:
        assert s.get(models.FailureCluster, other) is not None


async def test_cluster_triage_sorts_before_paging_and_keeps_denominators(client, sync_db):
    headers = {"Authorization": "Bearer " + await _owner_token(client)}
    pid = (await client.get("/auth/me", headers=headers)).json()["project_id"]
    with sync_db() as s:
        for agent in ("a", "b"):
            s.add(models.Agent(id=agent, project_id=pid, slug=agent))
        for key, agent, count, severity, status in [
            ("big", "a", 30, "medium", "OPEN"),
            ("small", "b", 8, "HIGH", "OPEN"),
            ("closed", "a", 70, "low", "PROMOTED"),
            ("unrated", "b", 12, "", "OPEN"),
            ("noise", "b", 3, "high", "OPEN"),
        ]:
            s.add(models.FailureCluster(
                id=key, agent_id=agent, project_id=pid, cluster_key=key,
                count=count, severity=severity, status=status,
            ))
        s.commit()
    _seed_cluster(sync_db, "other", "not ours")

    async def page(**params):
        response = await client.get(
            "/api/clusters", params={"min_size": 5, "limit": 1, **params}, headers=headers
        )
        assert response.status_code == 200, response.text
        return response.json()

    default = await page()
    assert default["total"] == 4 and default["open"] == 3
    assert default["items"][0]["id"] == "closed"
    impact = await page(sort="impact", open_only=True)
    assert impact["total"] == impact["open"] == 3
    assert impact["items"][0]["id"] == "unrated"
    assert impact["items"][0]["agent_total"] == 20
    last = await page(sort="impact", open_only=True, offset=2)
    assert last["items"][0]["id"] == "big" and last["items"][0]["agent_total"] == 100
    assert (await page(sort="severity"))["items"][0]["id"] == "small"
    low = await page(sort="severity", direction="asc", open_only=True)
    assert low["items"][0]["id"] == "big"
    assert (await page(sort="frequency", direction="asc"))["items"][0]["id"] == "small"
