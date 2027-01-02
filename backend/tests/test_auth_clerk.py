"""Clerk RS256 verification + idempotent upsert, with a locally-generated keypair and a faked JWKS."""

from __future__ import annotations

import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import func, select

from tracely.auth import clerk
from tracely.auth.principal import AuthError, resolve_principal
from tracely.config import settings
from tracely.infrastructure.db import models

_ISSUER = "https://test.clerk.accounts.dev"


@pytest.fixture
def rsa_keys():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    pub = (
        key.public_key()
        .public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        .decode()
    )
    return priv, pub


@pytest.fixture
def clerk_mode(monkeypatch, rsa_keys):
    _, pub = rsa_keys
    monkeypatch.setattr(settings, "auth_mode", "clerk")
    monkeypatch.setattr(settings, "clerk_issuer", _ISSUER)
    monkeypatch.setattr(settings, "clerk_audience", "")

    class _FakeKey:
        key = pub

    class _FakeClient:
        def get_signing_key_from_jwt(self, token):
            return _FakeKey()

    monkeypatch.setattr(clerk, "_client", lambda: _FakeClient())
    return rsa_keys


def _token(priv: str, **claims) -> str:
    base = {"iss": _ISSUER, "sub": "user_123", "exp": int(time.time()) + 600}
    base.update(claims)
    return jwt.encode(base, priv, algorithm="RS256")


async def test_clerk_jwt_upserts_and_is_idempotent(session, clerk_mode):
    priv, _ = clerk_mode
    token = _token(priv, sub="user_abc", org_id="org_1", org_role="org:admin", email="z@x.test")

    p1 = await resolve_principal(token=token, x_project=None, session=session)
    assert p1.kind == "clerk" and p1.role == "ADMIN" and p1.user_id

    p2 = await resolve_principal(token=token, x_project=None, session=session)
    assert p2.project_id == p1.project_id and p2.user_id == p1.user_id

    async def _count(model):
        return (await session.execute(select(func.count()).select_from(model))).scalar_one()

    assert await _count(models.User) == 1
    assert await _count(models.Organization) == 1
    assert await _count(models.Project) == 1
    assert await _count(models.OrgMembership) == 1
    # None is minted: its value could be shown to nobody, and a revoked last key would come back.
    assert await _count(models.IngestKey) == 0


async def test_clerk_org_is_a_company_account(session, clerk_mode):
    """A Clerk org maps to a company organization, and everyone in it lands in the SAME one —
    which is what makes their workspaces shared and their quota a single pool."""
    priv, _ = clerk_mode
    admin = _token(priv, sub="user_admin", org_id="org_9", org_role="org:admin")
    member = _token(priv, sub="user_member", org_id="org_9", org_role="org:member")

    p_admin = await resolve_principal(token=admin, x_project=None, session=session)
    p_member = await resolve_principal(token=member, x_project=None, session=session)

    assert p_admin.organization_id == p_member.organization_id
    assert p_admin.project_id == p_member.project_id
    assert p_admin.role == "ADMIN" and p_member.role == "MEMBER"
    org = await session.get(models.Organization, p_admin.organization_id)
    assert org.kind == "company"
    n = (
        await session.execute(select(func.count()).select_from(models.Organization))
    ).scalar_one()
    assert n == 1  # the second sign-in joined the org, it didn't mint another


async def test_clerk_personal_account_is_a_personal_org(session, clerk_mode):
    priv, _ = clerk_mode
    p = await resolve_principal(token=_token(priv, sub="solo"), x_project=None, session=session)
    assert p.role == "OWNER"  # no org → personal workspace owned by the user
    org = await session.get(models.Organization, p.organization_id)
    assert org.kind == "personal"  # 1 workspace, 1 seat, un-joinable


async def test_clerk_alg_confusion_rejected(session, clerk_mode):
    # The classic alg-confusion attack swaps RS256→HS256 so the verifier HMACs with the public key. Our
    # defense is pinning algorithms=["RS256"], which rejects *any* HS256 token at the algorithm check —
    # so an HS256 token signed with an arbitrary secret must also be refused. (PyJWT additionally blocks
    # encoding HS256 with a PEM key, which is why we sign with a plain string here.)
    forged = jwt.encode(
        {"iss": _ISSUER, "sub": "attacker", "exp": int(time.time()) + 600},
        "attacker-chosen-secret",
        algorithm="HS256",
    )
    with pytest.raises(AuthError) as e:
        await resolve_principal(token=forged, x_project=None, session=session)
    assert e.value.status == 401


async def test_clerk_wrong_issuer_rejected(session, clerk_mode):
    priv, _ = clerk_mode
    bad = _token(priv, iss="https://evil.example.com")
    with pytest.raises(AuthError):
        await resolve_principal(token=bad, x_project=None, session=session)


async def test_switching_into_a_clerk_org_needs_that_org_in_the_token(session, clerk_mode):
    """Our membership row for a Clerk org outlives the user's removal from it in Clerk, so the
    switcher header may name a Clerk org only when the verified token does too."""
    priv, _ = clerk_mode
    in_a = _token(priv, sub="user_mover", org_id="org_a", org_role="org:admin")
    in_b = _token(priv, sub="user_mover", org_id="org_b", org_role="org:member")
    personal = _token(priv, sub="user_mover")

    p_a = await resolve_principal(token=in_a, x_project=None, session=session)
    p_b = await resolve_principal(token=in_b, x_project=None, session=session)
    p_personal = await resolve_principal(token=personal, x_project=None, session=session)

    # Now removed from org_a in Clerk: tokens only ever carry org_b. The stale row must not let
    # the header carry the old ADMIN role back in.
    with pytest.raises(AuthError) as e:
        await resolve_principal(token=in_b, x_project=p_a.project_id, session=session)
    assert e.value.status == 403

    # The token's own org still resolves, header or not.
    same = await resolve_principal(token=in_a, x_project=p_a.project_id, session=session)
    assert same.project_id == p_a.project_id and same.role == "ADMIN"

    # A personal account is one seat that is never shared, so it stays reachable from any token.
    mine = await resolve_principal(token=in_b, x_project=p_personal.project_id, session=session)
    assert mine.project_id == p_personal.project_id and mine.role == "OWNER"
    assert p_b.project_id != p_personal.project_id


async def test_switching_into_a_tracely_native_org_is_unchanged(session, clerk_mode):
    """Memberships of an org Tracely created itself are Tracely's own records, so they stay the
    authority there even in Clerk mode."""
    from tracely.auth import provisioning

    priv, _ = clerk_mode
    tok = _token(priv, sub="user_native", org_id="org_z", org_role="org:member")
    p = await resolve_principal(token=tok, x_project=None, session=session)
    org = await provisioning.create_organization(
        session, name="Clerk Org", kind="company", owner_user_id=p.user_id
    )
    ws = models.Project(
        id="ws-native", slug="ws-native", name="native", source="local", organization_id=org.id
    )
    session.add(ws)
    await session.commit()

    got = await resolve_principal(token=tok, x_project="ws-native", session=session)
    assert got.project_id == "ws-native" and got.role == "OWNER"


async def test_an_org_backfilled_before_0023_is_still_guarded(session, clerk_mode):
    """Migration 0023 gave pre-existing Clerk workspaces an org with a generated slug, so a slug
    check missed them. The org is recognised by the Clerk workspace it holds."""
    from tracely.auth import provisioning

    priv, _ = clerk_mode
    tok = _token(priv, sub="user_legacy", org_id="org_new", org_role="org:member")
    p = await resolve_principal(token=tok, x_project=None, session=session)
    legacy = await provisioning.create_organization(
        session, name="Org org_old", kind="company", owner_user_id=p.user_id
    )
    session.add(models.Project(
        id="ws-legacy", slug="clerk-org_old", name="old", source="clerk", external_id="org_old",
        organization_id=legacy.id,
    ))
    await session.commit()
    with pytest.raises(AuthError) as e:
        await resolve_principal(token=tok, x_project="ws-legacy", session=session)
    assert e.value.status == 403


async def test_me_lists_only_the_clerk_org_in_the_token(session, clerk_mode):
    """Listing another Clerk org's workspace offered a switch that then 403s every request,
    `/auth/me` included — a user stuck until they sign out."""
    from tracely.api.routers.auth import _build_me

    priv, _ = clerk_mode
    in_a = _token(priv, sub="user_lister", org_id="org_la", org_role="org:admin")
    in_b = _token(priv, sub="user_lister", org_id="org_lb", org_role="org:member")
    p_a = await resolve_principal(token=in_a, x_project=None, session=session)
    personal = await resolve_principal(
        token=_token(priv, sub="user_lister"), x_project=None, session=session
    )
    p_b = await resolve_principal(token=in_b, x_project=None, session=session)

    me = await _build_me(p_b, session)
    listed = {w.id for w in me.projects}
    assert p_b.project_id in listed and personal.project_id in listed
    assert p_a.project_id not in listed
    assert p_a.organization_id not in {o.id for o in me.organizations}
