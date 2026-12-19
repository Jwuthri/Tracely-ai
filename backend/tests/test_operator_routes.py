"""Deployment-wide views count across every tenant, so they are for the people who run the
deployment — named in `OPERATOR_USER_IDS` — not for any signed-in user. With public signup on,
"signed in" means "anyone on the internet"."""

from __future__ import annotations

import contextlib

import pytest

from tracely.auth import tokens
from tracely.config import settings

FUNNEL = "/api/admin/milestones/funnel"


@pytest.fixture(autouse=True)
def _no_db(monkeypatch):
    """The funnel query itself is covered by test_milestones; here only the gate matters."""
    import tracely.api.routers.admin as admin_router
    import tracely.services.milestones as milestones

    monkeypatch.setattr(admin_router, "SyncSessionLocal", contextlib.nullcontext)
    monkeypatch.setattr(milestones, "funnel", lambda s: {"milestones": []})


async def test_a_signed_in_owner_is_not_an_operator(client, make_workspace, monkeypatch):
    monkeypatch.setattr(settings, "operator_user_ids", "")
    _proj, user, _key = await make_workspace("ws", "tk_op", "o@x.test")
    r = await client.get(FUNNEL, headers={"Authorization": f"Bearer {tokens.issue_session(user.id)}"})
    assert r.status_code == 403, r.text


async def test_a_named_operator_reads_the_funnel(client, make_workspace, monkeypatch):
    _proj, user, _key = await make_workspace("ws", "tk_op", "o@x.test")
    monkeypatch.setattr(settings, "operator_user_ids", f"someone-else, {user.id}")
    r = await client.get(FUNNEL, headers={"Authorization": f"Bearer {tokens.issue_session(user.id)}"})
    assert r.status_code == 200, r.text


async def test_an_ingest_key_is_never_an_operator(client, make_workspace, monkeypatch):
    _proj, user, _key = await make_workspace("ws", "tk_op", "o@x.test")
    monkeypatch.setattr(settings, "operator_user_ids", user.id)
    r = await client.get(FUNNEL, headers={"Authorization": "Bearer tk_op"})
    assert r.status_code == 403


async def test_dev_mode_has_no_one_to_check(client, make_workspace, monkeypatch):
    """Dev mode has no human auth (and prod refuses to boot in it): its key acts as OWNER."""
    monkeypatch.setattr(settings, "operator_user_ids", "")
    monkeypatch.setattr(settings, "auth_mode", "dev")
    await make_workspace("ws", "tk_op", "o@x.test")
    r = await client.get(FUNNEL, headers={"Authorization": "Bearer tk_op"})
    assert r.status_code == 200, r.text
