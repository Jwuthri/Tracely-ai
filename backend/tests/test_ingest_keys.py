"""Ingest keys: stored hashed, shown once, revoked at once, managed by owners and admins only."""

from __future__ import annotations

import hashlib
import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from tracely.auth import AuthError, ingest_keys, resolve_principal
from tracely.auth.tokens import issue_session
from tracely.config import settings
from tracely.infrastructure.db import models
from tracely.infrastructure.db.base import Base

PATH = "/api/ingest-keys"


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def test_a_key_is_shown_once_stored_hashed_and_dies_at_once(client, make_workspace, session):
    project, owner, _ = await make_workspace("ws", "tk_old", "o@x.test")
    person = bearer(issue_session(owner.id))
    made = await client.post(PATH, json={"name": "  Checkout CI "}, headers=person)
    assert made.status_code == 200, made.text
    raw, key_id = made.json()["key"], made.json()["id"]

    row = await session.get(models.IngestKey, key_id)
    assert row.project_id == project.id and row.key is None
    assert row.digest == hashlib.sha256(raw.encode()).hexdigest()
    stored = [str(getattr(row, c.name)) for c in models.IngestKey.__table__.columns]
    assert raw not in stored

    listed = (await client.get(PATH, headers=person)).json()
    mine = next(k for k in listed if k["id"] == key_id)
    assert mine["name"] == "Checkout CI" and raw.startswith(mine["prefix"])
    assert "key" not in mine and raw not in str(listed) and len(mine["prefix"]) == 10

    me = await client.get("/auth/me", headers=bearer(raw))
    assert me.status_code == 200 and me.json()["project_id"] == project.id
    assert raw not in me.text
    assert next(k for k in (await client.get(PATH, headers=person)).json() if k["id"] == key_id)[
        "last_used_at"
    ]

    assert (await client.delete(f"{PATH}/{key_id}", headers=person)).status_code == 200
    assert (await client.get("/auth/me", headers=bearer(raw))).status_code == 401
    assert (await client.get("/auth/me", headers=bearer("tk_old"))).status_code == 200


@pytest.mark.parametrize("role,allowed", [("OWNER", 200), ("ADMIN", 200), ("MEMBER", 403)])
async def test_members_see_keys_but_cannot_manage_them(client, make_workspace, role, allowed):
    _, user, key = await make_workspace("ws", "tk_a", "u@x.test", role=role)
    person = bearer(issue_session(user.id))
    assert (await client.get(PATH, headers=person)).status_code == 200
    assert (await client.post(PATH, json={"name": "n"}, headers=person)).status_code == allowed
    assert (await client.delete(f"{PATH}/{key.id}", headers=person)).status_code == allowed


async def test_another_tenants_key_is_neither_listed_nor_revocable(client, make_workspace):
    _, a, _ = await make_workspace("a", "tk_a", "a@x.test")
    _, _, theirs = await make_workspace("b", "tk_b", "b@x.test")
    person = bearer(issue_session(a.id))
    assert theirs.id not in str((await client.get(PATH, headers=person)).json())
    assert (await client.delete(f"{PATH}/{theirs.id}", headers=person)).status_code == 404
    assert (await client.get("/auth/me", headers=bearer("tk_b"))).status_code == 200


async def test_an_ingest_key_cannot_mint_even_as_the_dev_mode_owner(
    client, make_workspace, monkeypatch
):
    _, _, key = await make_workspace("ws", "tk_dev", "o@x.test")
    monkeypatch.setattr(settings, "auth_mode", "dev")
    for method, path in (("POST", PATH), ("DELETE", f"{PATH}/{key.id}")):
        r = await client.request(method, path, json={"name": "n"}, headers=bearer("tk_dev"))
        assert r.status_code == 403, r.text


@pytest.mark.parametrize(
    "body", [{}, {"name": " "}, {"name": "x" * 101}, {"name": "n", "key": "tk_mine"}]
)
async def test_a_bad_name_or_a_chosen_value_is_refused(client, make_workspace, body):
    _, user, _ = await make_workspace("ws", "tk_a", "o@x.test")
    r = await client.post(PATH, json=body, headers=bearer(issue_session(user.id)))
    assert r.status_code == 422


async def test_last_used_is_written_once_per_window_and_never_fails_a_request(
    session, make_workspace, monkeypatch
):
    _, _, key = await make_workspace("ws", "tk_a", "o@x.test")

    async def use():
        await resolve_principal(token="tk_a", x_project=None, session=session)
        await session.refresh(key)
        return key.last_used_at

    first = await use()
    assert first is not None and await use() == first
    key.last_used_at = datetime.now(UTC) - ingest_keys.LAST_USED_EVERY - timedelta(seconds=1)
    await session.commit()
    assert await use() >= first

    key.last_used_at = None
    await session.commit()

    async def down():
        raise RuntimeError("read-only")

    monkeypatch.setattr(session, "commit", down)
    principal = await resolve_principal(token="tk_a", x_project=None, session=session)
    assert principal.kind == "ingest"


async def test_an_internal_key_expires_and_stays_out_of_the_list(session, make_workspace):
    project, _, _ = await make_workspace("ws", "tk_a", "o@x.test")
    _, live = await ingest_keys.mint_internal(session, project.id, "Demo", timedelta(minutes=1))
    _, dead = await ingest_keys.mint_internal(session, project.id, "Demo", timedelta(minutes=-1))
    assert (
        await resolve_principal(token=live, x_project=None, session=session)
    ).project_id == project.id
    with pytest.raises(AuthError):
        await resolve_principal(token=dead, x_project=None, session=session)
    assert [k.name for k in await ingest_keys.listing(session, project.id)] == [""]


def test_the_nightly_sweep_keeps_plaintext_until_the_rollback_window_closes():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(
        engine,
        tables=[
            models.Organization.__table__,
            models.Project.__table__,
            models.IngestKey.__table__,
        ],
    )
    with Session(engine) as s:
        now, day = datetime.now(UTC), timedelta(days=1)
        long_ago = now - 400 * day
        for name, migrated_at, created_at in (
            ("inside", now - 13 * day, long_ago),
            ("outside", now - 15 * day, long_ago),
            # Created by the previous release while both were running: never stamped.
            ("rollout", None, now - day),
            ("rollout-old", None, now - 15 * day),
        ):
            s.add(
                models.IngestKey(
                    id=name,
                    project_id="p",
                    key=f"tk_{name}",
                    migrated_at=migrated_at,
                    created_at=created_at,
                )
            )
        s.add(
            models.IngestKey(
                id="gone",
                project_id="p",
                digest="d",
                expires_at=datetime.now(UTC) - timedelta(hours=1),
            )
        )
        s.commit()
        assert ingest_keys.sweep(s) == {"expired": 1, "cleared": 2}
        s.expire_all()
        for name, kept in (
            ("inside", True),
            ("outside", False),
            ("rollout", True),
            ("rollout-old", False),
        ):
            raw = f"tk_{name}"
            row = s.scalar(select(models.IngestKey).where(ingest_keys.matches(raw)))
            assert row.id == name and row.key == (raw if kept else None)
            assert row.digest == ingest_keys.digest(raw) and row.prefix == raw[:10]
        assert ingest_keys.sweep(s) == {"expired": 0, "cleared": 0}


def test_the_rollback_window_is_the_one_the_runbook_states():
    runbook = (Path(__file__).parents[2] / "guides/DEPLOY.md").read_text()
    assert f"**{ingest_keys.PLAINTEXT_DAYS} days** after the migration" in runbook


def test_the_migration_fills_in_the_digest_of_existing_keys(monkeypatch):
    path = Path(__file__).parents[1] / "migrations/versions/0082_ingest_keys_and_user_actions.py"
    spec = importlib.util.spec_from_file_location("m0082", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with create_engine("sqlite://").begin() as conn:
        conn.execute(text("CREATE TABLE ingest_keys (id VARCHAR, project_id VARCHAR, key VARCHAR)"))
        conn.execute(text("INSERT INTO ingest_keys VALUES ('k', 'p', 'tk_from_before')"))
        with Operations.context(MigrationContext.configure(conn)):
            # SQLite has no ALTER COLUMN; the nullability change is Postgres-only here.
            monkeypatch.setattr(migration.op, "alter_column", lambda *a, **k: None)
            migration.upgrade()
        row = conn.execute(text("SELECT key, digest, prefix, name FROM ingest_keys")).one()
        assert conn.execute(text("SELECT migrated_at FROM ingest_keys")).scalar() is not None
    assert row == ("tk_from_before", ingest_keys.digest("tk_from_before"), "tk_from_be", "")
