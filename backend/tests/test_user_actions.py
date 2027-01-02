"""The log of user actions: what it records, what it never stores, and who may read it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from inspect import isfunction
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from tracely.api import user_actions
from tracely.api.main import app
from tracely.api.routers import evaluators
from tracely.auth.tokens import issue_session
from tracely.config import settings
from tracely.infrastructure.db import models, repositories
from tracely.infrastructure.db import dashboards
from tracely.infrastructure.db import user_actions as store

PATH = "/api/user-actions"


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def entries(session) -> list[models.UserAction]:
    return list(await session.scalars(select(models.UserAction).order_by(models.UserAction.id)))


async def test_key_changes_name_the_person_and_never_hold_the_value(
    client, make_workspace, session
):
    project, owner, _ = await make_workspace("ws", "tk_a", "o@x.test")
    person = bearer(issue_session(owner.id))
    made = (await client.post("/api/ingest-keys", json={"name": "CI"}, headers=person)).json()
    await client.delete(f"/api/ingest-keys/{made['id']}", headers=person)
    created, revoked = await entries(session)
    assert (created.area, created.action, created.target) == ("keys", "create_ingest_key", "CI")
    assert (revoked.action, revoked.target) == ("revoke_ingest_key", "CI")
    assert created.actor == "o@x.test" and created.actor_id == owner.id
    assert created.project_id == project.id and created.organization_id == project.organization_id
    log = (await client.get(PATH, headers=person)).text
    assert made["key"] not in log


async def test_an_experiment_key_is_named_and_a_missing_one_is_not_called_revoked(
    client, make_workspace, session
):
    _, owner, _ = await make_workspace("ws", "tk_a", "o@x.test")
    _, other, _ = await make_workspace("b", "tk_b", "b@x.test")
    await (await session.connection()).run_sync(models.ExperimentKey.__table__.create)
    await session.commit()
    path, person = "/api/experiment-keys", bearer(issue_session(owner.id))
    plan = {"name": "Notebook", "scopes": ["read"]}
    made = (await client.post(path, json=plan, headers=person)).json()
    for who, key_id in ((person, "nope"), (bearer(issue_session(other.id)), made["id"])):
        assert (await client.delete(f"{path}/{key_id}", headers=who)).status_code == 404
    assert (await client.delete(f"{path}/{made['id']}", headers=person)).status_code == 200
    assert (await client.delete(f"{path}/{made['id']}", headers=person)).status_code == 404
    rows = await entries(session)
    assert [(r.action, r.target) for r in rows] == [
        ("create_experiment_key", "Notebook"),
        ("revoke_experiment_key", "Notebook"),
    ]
    assert made["key"] not in str([(r.target, r.detail) for r in rows])


async def test_sign_ins_and_failures_are_recorded_for_known_accounts_only(
    client, make_workspace, session
):
    await make_workspace("ws", "tk_a", "o@x.test", password="right-password")
    for email, password, status in (
        ("o@x.test", "wrong-password", 401),
        ("nobody@x.test", "wrong-password", 401),
        ("o@x.test", "right-password", 200),
    ):
        r = await client.post("/auth/login", json={"email": email, "password": password})
        assert r.status_code == status
        if status == 401:
            assert r.json() == {"detail": "invalid email or password"}
    rows = await entries(session)
    assert [(r.actor, r.action) for r in rows] == [
        ("o@x.test", "sign_in_failed"),
        ("o@x.test", "sign_in"),
    ]
    assert "password" not in str([(r.target, r.detail) for r in rows])


async def test_invites_and_member_removal(client, make_workspace, session):
    project, owner, _ = await make_workspace("ws", "tk_a", "o@x.test")
    person = bearer(issue_session(owner.id))
    invite = {"email": "new@x.test", "role": "ADMIN"}
    made = (await client.post("/auth/invitations", json=invite, headers=person)).json()
    joined = await client.post(
        "/auth/invitations/accept", json={"token": made["token"], "password": "long-enough-1"}
    )
    gone = await client.delete(f"/auth/members/{joined.json()['user_id']}", headers=person)
    assert gone.status_code == 200, gone.text
    rows = await entries(session)
    assert [(r.actor, r.action, r.target) for r in rows] == [
        ("o@x.test", "create_invitation", "new@x.test"),
        ("new@x.test", "accept_invitation", ""),
        ("o@x.test", "remove_member", "new@x.test"),
    ]
    assert rows[0].detail == {"role": "ADMIN"}
    assert made["token"] not in str([(r.target, r.detail) for r in rows])


async def test_joining_an_organization_is_not_told_to_the_others(client, make_workspace, session):
    _, owner, _ = await make_workspace("a", "tk_a", "a@x.test")
    other, _, _ = await make_workspace("b", "tk_b", "b@x.test", password="long-enough-1")
    made = await client.post(
        "/auth/invitations",
        json={"email": "b@x.test", "role": "MEMBER"},
        headers=bearer(issue_session(owner.id)),
    )
    await client.post(
        "/auth/invitations/accept",
        json={"token": made.json()["token"], "password": "long-enough-1"},
    )
    assert other.organization_id not in {r.organization_id for r in await entries(session)}


async def test_refused_requests_and_reads_leave_no_entry(client, make_workspace, session):
    _, member, key = await make_workspace("ws", "tk_a", "m@x.test", role="MEMBER")
    person = bearer(issue_session(member.id))
    assert (await client.delete(f"/api/ingest-keys/{key.id}", headers=person)).status_code == 403
    assert (await client.get("/api/ingest-keys", headers=person)).status_code == 200
    assert await entries(session) == []


@pytest.mark.parametrize("role,status", [("OWNER", 200), ("ADMIN", 200), ("MEMBER", 403)])
async def test_only_owners_and_admins_read_it(client, make_workspace, role, status):
    _, user, _ = await make_workspace("ws", "tk_a", "u@x.test", role=role)
    assert (await client.get(PATH, headers=bearer(issue_session(user.id)))).status_code == status


async def test_the_dev_mode_key_does_not_read_it(client, make_workspace, monkeypatch):
    await make_workspace("ws", "tk_a", "o@x.test")
    monkeypatch.setattr(settings, "auth_mode", "dev")
    assert (await client.get(PATH, headers=bearer("tk_a"))).status_code == 403


async def test_it_is_scoped_filtered_and_paged(client, make_workspace, session):
    a, owner, _ = await make_workspace("a", "tk_a", "a@x.test")
    b, _, _ = await make_workspace("b", "tk_b", "b@x.test")
    now = datetime.now(UTC)
    for i, (project, area, target) in enumerate(
        [(a, "keys", "one"), (a, "access", "100%"), (a, "keys", "two"), (b, "keys", "secret-b")]
    ):
        session.add(
            models.UserAction(
                at=now - timedelta(days=10 - i),
                organization_id=project.organization_id,
                project_id=project.id,
                actor="a@x.test",
                actor_kind="local",
                area=area,
                action="x",
                target=target,
                detail={},
            )
        )
    await session.commit()
    person = bearer(issue_session(owner.id))

    async def read(**params):
        r = await client.get(PATH, params=params, headers=person)
        assert r.status_code == 200, r.text
        return r.json()

    page = await read(limit=2)
    assert [i["target"] for i in page["items"]] == ["two", "100%"]
    assert page["items"][0]["workspace"] == "a"
    assert page["areas"] == ["access", "keys"] and page["retention_days"] == 365
    rest = await read(limit=2, before=page["next"])
    assert [i["target"] for i in rest["items"]] == ["one"] and rest["next"] is None
    assert [i["target"] for i in (await read(area="keys"))["items"]] == ["two", "one"]
    assert [i["target"] for i in (await read(search="0%"))["items"]] == ["100%"]
    since = (now - timedelta(days=8, hours=1)).isoformat()
    assert [i["target"] for i in (await read(since=since))["items"]] == ["two"]
    assert [i["target"] for i in (await read(until=since))["items"]] == ["100%", "one"]


def test_the_log_survives_its_organization():
    """Deleting an organization must not be a way to delete the record of what was done in it."""
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(
        engine,
        tables=[
            models.Organization.__table__,
            models.OrgMembership.__table__,
            models.User.__table__,
            models.Project.__table__,
            models.Invitation.__table__,
            models.UserAction.__table__,
        ],
    )
    with Session(engine) as s:
        s.add(models.Organization(id="o", name="Acme", slug="acme", kind="company"))
        s.add(
            models.UserAction(
                organization_id="o",
                actor="o@x.test",
                actor_kind="local",
                area="access",
                action="x",
            )
        )
        s.commit()
        assert repositories.organization_delete(s, "o") == {"organizations": 1}
        assert len(s.scalars(select(models.UserAction)).all()) == 1


async def test_an_unwritable_log_does_not_undo_or_hide_the_action(
    client, make_workspace, monkeypatch
):
    _, owner, _ = await make_workspace("ws", "tk_a", "o@x.test")

    async def down(*a, **k):
        raise RuntimeError("db away")

    monkeypatch.setattr(store, "append", down)
    r = await client.post(
        "/api/ingest-keys", json={"name": "CI"}, headers=bearer(issue_session(owner.id))
    )
    assert r.status_code == 200 and r.json()["key"]


async def test_an_evaluator_edit_records_its_author_and_fields_not_its_prompt(
    client, make_workspace, session, monkeypatch
):
    """Evaluators are editable with an ingest key, so the key is named as the actor."""
    project, owner, _ = await make_workspace("ws", "tk_a", "o@x.test")
    sync = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    models.Base.metadata.create_all(
        sync,
        tables=[
            models.Organization.__table__,
            models.Project.__table__,
            models.Evaluator.__table__,
            models.EvaluatorRevision.__table__,
        ],
    )
    monkeypatch.setattr(
        evaluators, "SyncSessionLocal", lambda: Session(sync, expire_on_commit=False)
    )
    eid = str(uuid4())
    with Session(sync) as s:
        s.add(
            models.Evaluator(
                id=eid,
                project_id=project.id,
                name="Tone",
                kind="structural",
                score_name="tone",
                level="AGENT_RUN",
                config={"check": "no_error"},
                revision=1,
            )
        )
        s.commit()
    monkeypatch.setattr(evaluators, "_validate_evaluator", lambda *a: None)
    for token in (issue_session(owner.id), "tk_a"):
        r = await client.patch(
            f"/api/evaluators/{eid}",
            headers=bearer(token),
            json={"description": f"private words {token[:4]}"},
        )
        assert r.status_code == 200, r.text
    first, second = await entries(session)
    assert (first.actor, first.area, first.action) == ("o@x.test", "evaluators", "update_evaluator")
    assert first.target == "Tone"
    assert first.detail == {"revision": 2, "changed": ["description"]}
    assert second.actor_kind == "ingest" and second.actor and second.detail["revision"] == 3
    assert "private" not in str([first.detail, second.detail])


async def test_saving_a_prompt_or_dashboard_names_it(
    client, make_workspace, session
):
    _, owner, _ = await make_workspace("ws", "tk_a", "o@x.test")
    conn = await session.connection()
    for table in (models.PromptVersion.__table__, dashboards.Dashboard.__table__):
        await conn.run_sync(table.create, checkfirst=True)
    await session.commit()
    headers = bearer(issue_session(owner.id))
    prompt = {"name": "support", "messages": [{"role": "system", "content": "private words"}]}
    board = {"name": "Costs", "config": {"days": 7, "filters": [], "charts": []}}
    for path, body in (("/api/prompts", prompt), ("/api/dashboards", board)):
        r = await client.post(path, json=body, headers=headers)
        assert r.status_code < 300, r.text
    logged = await entries(session)
    assert [(e.area, e.action, e.target) for e in logged] == [
        ("prompts", "save_version", "support"),
        ("dashboards", "create_dashboard", "Costs"),
    ]
    assert "private" not in str([e.detail for e in logged])


def test_every_listed_name_is_a_real_route():
    """`SKIP` and `EXTRA` name functions. A rename would silently stop or start recording one."""
    names = set()

    def walk(routes):
        for r in routes:
            if hasattr(r, "original_router"):
                walk(r.original_router.routes)
            elif isfunction(getattr(r, "endpoint", None)):
                names.add(f"{r.endpoint.__module__.rsplit('.', 1)[-1]}.{r.endpoint.__name__}")

    walk(app.routes)
    renamed = {n for n in user_actions.RENAME if "." in n}
    assert (user_actions.SKIP | user_actions.EXTRA | renamed) - names == set()


def test_entries_expire_after_the_stated_year():
    engine = create_engine("sqlite://")
    models.UserAction.__table__.create(engine)
    with Session(engine) as s:
        for days in (364, 366):
            s.add(
                models.UserAction(
                    at=datetime.now(UTC) - timedelta(days=days),
                    organization_id="o",
                    actor=str(days),
                    actor_kind="local",
                    area="a",
                    action="b",
                    target="",
                    detail={},
                )
            )
        s.commit()
        assert store.expire(s) == 1
        assert [r.actor for r in s.scalars(select(models.UserAction))] == ["364"]
