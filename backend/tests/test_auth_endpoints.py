"""End-to-end local-mode auth via the ASGI app: register → login → me, invite → accept, RBAC."""

from __future__ import annotations

from tracely.infrastructure import mailer


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_mailer_is_off_in_tests():
    """The invite tests below hit POST /auth/invitations for real. If the mailer is live they send
    real email to `@x.test`, and the bounce rate gets the sending domain suspended."""
    assert not mailer.email_enabled()


async def test_register_bootstrap_login_and_me(client):
    r = await client.post(
        "/auth/register",
        json={"email": "owner@x.test", "password": "hunter2-pw", "workspace_name": "Acme"},
    )
    assert r.status_code == 200, r.text
    token = r.json()["token"]

    me = await client.get("/auth/me", headers=_bearer(token))
    assert me.status_code == 200
    body = me.json()
    assert body["role"] == "OWNER"
    assert body["email"] == "owner@x.test"
    assert "ingest_keys" not in body, "/auth/me must never carry a credential"

    login = await client.post(
        "/auth/login", json={"email": "owner@x.test", "password": "hunter2-pw"}
    )
    assert login.status_code == 200


async def test_second_registration_is_invite_only(client):
    await client.post("/auth/register", json={"email": "owner@x.test", "password": "hunter2-pw"})
    r = await client.post(
        "/auth/register", json={"email": "intruder@x.test", "password": "hunter2-pw"}
    )
    assert r.status_code == 409


async def test_login_wrong_password_is_401(client):
    await client.post("/auth/register", json={"email": "owner@x.test", "password": "hunter2-pw"})
    r = await client.post("/auth/login", json={"email": "owner@x.test", "password": "WRONG-pw"})
    assert r.status_code == 401


async def test_invite_accept_and_rbac(client):
    reg = await client.post(
        "/auth/register", json={"email": "owner@x.test", "password": "hunter2-pw"}
    )
    owner = reg.json()["token"]

    inv = await client.post(
        "/auth/invitations",
        json={"email": "teammate@x.test", "role": "MEMBER"},
        headers=_bearer(owner),
    )
    assert inv.status_code == 200, inv.text
    raw = inv.json()["token"]

    acc = await client.post(
        "/auth/invitations/accept", json={"token": raw, "password": "newpass-12"}
    )
    assert acc.status_code == 200, acc.text
    member = acc.json()["token"]

    me = await client.get("/auth/me", headers=_bearer(member))
    assert me.json()["role"] == "MEMBER"

    # a MEMBER cannot create invitations
    forbidden = await client.post(
        "/auth/invitations", json={"email": "x@y.z", "role": "MEMBER"}, headers=_bearer(member)
    )
    assert forbidden.status_code == 403


async def test_accept_invite_is_single_use(client):
    reg = await client.post(
        "/auth/register", json={"email": "owner@x.test", "password": "hunter2-pw"}
    )
    inv = await client.post(
        "/auth/invitations",
        json={"email": "t@x.test", "role": "MEMBER"},
        headers=_bearer(reg.json()["token"]),
    )
    raw = inv.json()["token"]
    a1 = await client.post("/auth/invitations/accept", json={"token": raw, "password": "newpass-12"})
    a2 = await client.post("/auth/invitations/accept", json={"token": raw, "password": "newpass-12"})
    assert a1.status_code == 200 and a2.status_code == 400


async def test_revoke_invitation_invalidates_token(client):
    reg = await client.post(
        "/auth/register", json={"email": "owner@x.test", "password": "hunter2-pw"}
    )
    owner = reg.json()["token"]

    inv = await client.post(
        "/auth/invitations",
        json={"email": "teammate@x.test", "role": "MEMBER"},
        headers=_bearer(owner),
    )
    assert inv.status_code == 200, inv.text
    invite_id, raw = inv.json()["id"], inv.json()["token"]

    rev = await client.delete(f"/auth/invitations/{invite_id}", headers=_bearer(owner))
    assert rev.status_code == 200, rev.text

    # the invite now shows as REVOKED in the listing
    listing = await client.get("/auth/invitations", headers=_bearer(owner))
    statuses = {i["id"]: i["status"] for i in listing.json()}
    assert statuses.get(invite_id) == "REVOKED"

    # and the revoked token can no longer be accepted
    acc = await client.post(
        "/auth/invitations/accept", json={"token": raw, "password": "newpass-12"}
    )
    assert acc.status_code == 400, acc.text


async def test_create_workspace_adds_membership(client):
    reg = await client.post(
        "/auth/register",
        json={"email": "owner@x.test", "password": "hunter2-pw", "workspace_name": "First"},
    )
    owner = reg.json()["token"]

    me1 = (await client.get("/auth/me", headers=_bearer(owner))).json()
    assert len(me1["projects"]) == 1

    created = await client.post(
        "/auth/projects", json={"name": "Second WS"}, headers=_bearer(owner)
    )
    assert created.status_code == 200, created.text
    new = created.json()
    assert new["role"] == "OWNER" and new["name"] == "Second WS"

    me2 = (await client.get("/auth/me", headers=_bearer(owner))).json()
    assert {p["name"] for p in me2["projects"]} == {"First", "Second WS"}

    # selecting the new workspace (X-Tracely-Project) re-scopes /auth/me
    scoped = (
        await client.get(
            "/auth/me", headers={**_bearer(owner), "X-Tracely-Project": new["id"]}
        )
    ).json()
    assert scoped["project_id"] == new["id"]
    assert scoped["project_name"] == "Second WS"


async def test_create_workspace_rejects_ingest_key_principal(client):
    # an ingest-key principal (SDK/dev) has role=None — `require_role` rejects it outright, so an
    # SDK credential can never mint workspaces (or seats) on the account it belongs to
    reg = await client.post(
        "/auth/register", json={"email": "owner@x.test", "password": "hunter2-pw"}
    )
    created = await client.post(
        "/api/ingest-keys", json={"name": "CI"}, headers=_bearer(reg.json()["token"])
    )
    ingest_key = created.json()["key"]
    r = await client.post("/auth/projects", json={"name": "Nope"}, headers=_bearer(ingest_key))
    assert r.status_code == 403


async def test_missing_credentials_is_401(client):
    r = await client.get("/auth/me")
    assert r.status_code == 401


async def test_bogus_ingest_key_is_401(client):
    # the broadened dependency still rejects unknown ingest keys before any data access
    r = await client.get("/api/traces", headers=_bearer("tk_bogus"))
    assert r.status_code == 401
