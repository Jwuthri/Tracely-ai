"""Auth endpoints. Mounted per-mode in api/main.py:
  - common_router : /auth/me, /auth/logout            (always)
  - local_router  : register/login/invitations        (AUTH_MODE=local)
  - clerk_router  : /auth/sync                         (AUTH_MODE=clerk)
"""

from __future__ import annotations

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from tracely.api.auth import get_principal, require_role
from tracely.api.ratelimit import limit
from tracely.api.dto.auth import (
    AcceptInviteIn,
    ChangePasswordIn,
    ConfirmIn,
    CreateOrgIn,
    CreateProjectIn,
    ForgotPasswordIn,
    InviteIn,
    InviteOut,
    InviteSummary,
    LoginIn,
    MemberSummary,
    MeOut,
    OrgRef,
    ProjectRef,
    RegisterIn,
    ResetPasswordIn,
    SessionOut,
)
from tracely.api.user_actions import note, record_now, record_sign_in
from tracely.auth import invitations, password_reset, passwords, provisioning, queries, tokens
from tracely.auth.principal import Principal, select_membership
from tracely.config import settings
from tracely.domain.billing import KIND_COMPANY
from tracely.infrastructure import mailer
from tracely.infrastructure.spans import deletes
from tracely.infrastructure.db import repositories
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.session import get_session, get_sessionmaker
from tracely.services import purge_service

log = structlog.get_logger()

common_router = APIRouter()
local_router = APIRouter()
clerk_router = APIRouter()


async def _build_me(principal: Principal, session: AsyncSession) -> MeOut:
    project = await queries.get_project(session, principal.project_id)
    email = display_name = None
    projects: list[ProjectRef] = []
    orgs: list[OrgRef] = []
    if principal.user_id:
        user = await queries.get_user(session, principal.user_id)
        if user:
            email, display_name = user.email, user.display_name
        workspaces = await queries.user_workspaces(session, principal.user_id)
        org_rows = await provisioning.user_organizations(session, principal.user_id)
        if principal.kind == "clerk":
            workspaces, org_rows = await _clerk_reachable_only(
                principal, session, workspaces, org_rows
            )
        projects = [
            ProjectRef(
                id=p.id, name=p.name, slug=p.slug, role=role, organization_id=p.organization_id
            )
            for (p, role) in workspaces
        ]
        orgs = [
            OrgRef(id=o.id, name=o.name, slug=o.slug, kind=o.kind, plan=o.plan, role=role)
            for (o, role) in org_rows
        ]
    active_org = next((o for o in orgs if o.id == principal.organization_id), None)
    return MeOut(
        user_id=principal.user_id,
        email=email,
        display_name=display_name,
        role=principal.role,
        project_id=principal.project_id,
        project_name=project.name if project else None,
        organization_id=principal.organization_id,
        organization_name=active_org.name if active_org else None,
        organization_kind=active_org.kind if active_org else None,
        organization_plan=active_org.plan if active_org else None,
        projects=projects,
        organizations=orgs,
        can_create_organization=await provisioning.can_create_organization(
            session, principal.user_id
        ),
    )


async def _clerk_reachable_only(principal: Principal, session: AsyncSession, workspaces, orgs):
    """Leave out what the Clerk session cannot enter: workspaces of Clerk orgs other than the
    token's (`clerk.reachable`). Listing them offered a switch that 403s every request after it,
    `/auth/me` included, and named orgs the user may since have been removed from."""
    from tracely.auth import clerk

    org_ids = {o.id for o, _ in orgs} | {p.organization_id for p, _ in workspaces if p.organization_id}
    mirrored = await queries.clerk_orgs_mirrored(session, sorted(org_ids))
    token_org = principal.clerk_org_id
    workspaces = [
        (p, role)
        for p, role in workspaces
        if p.id == principal.project_id
        or clerk.reachable(
            p.source, p.external_id, mirrored.get(p.organization_id or "", set()), token_org
        )
    ]
    orgs = [
        (o, role)
        for o, role in orgs
        if o.id == principal.organization_id or not mirrored.get(o.id) or token_org in mirrored[o.id]
    ]
    return workspaces, orgs


async def _require_org(principal: Principal, session: AsyncSession):
    """The org backing the caller's active workspace, or a 400. Machine principals and the
    org-less projects a CLI seed creates have no account to act on."""
    if not principal.organization_id:
        raise HTTPException(400, "this workspace has no organization (signed-in users only)")
    org = await queries.get_organization(session, principal.organization_id)
    if org is None:
        raise HTTPException(404, "organization not found")
    return org


# ── common ────────────────────────────────────────────────────────────────────

@common_router.get("/auth/me", response_model=MeOut)
async def me(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> MeOut:
    return await _build_me(principal, session)


@common_router.post("/auth/logout")
async def logout() -> dict:
    # Stateless: the frontend clears the session cookie. (A token denylist is future work.)
    return {"ok": True}


@common_router.post("/auth/projects", response_model=ProjectRef)
async def create_project(
    body: CreateProjectIn,
    principal: Principal = Depends(require_role("OWNER", "ADMIN")),
    session: AsyncSession = Depends(get_session),
) -> ProjectRef:
    """Add a workspace to the caller's organization. Bounded by the org's plan: a personal
    account holds exactly one, so growing past it means creating an organization."""
    org = await _require_org(principal, session)
    await provisioning.assert_can_add_workspace(session, org)
    project = await provisioning.create_workspace(
        session, name=body.name, organization_id=org.id
    )
    note(target=project.name)
    return ProjectRef(
        id=project.id,
        name=project.name,
        slug=project.slug,
        role=principal.role or "OWNER",
        organization_id=org.id,
    )


@common_router.post("/auth/organizations", response_model=OrgRef)
async def create_organization(
    body: CreateOrgIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> OrgRef:
    """Create a company organization owned by the caller, with its first workspace. This is how a
    solo account becomes a team: personal accounts can't be joined, companies can."""
    if not principal.user_id:
        raise HTTPException(
            400, "creating an organization requires a signed-in user (AUTH_MODE=local or clerk)"
        )
    # Without this the account tier means nothing: each new org is a fresh free quota pool.
    await provisioning.assert_can_create_organization(session, principal.user_id)
    org = await provisioning.create_organization(
        session, name=body.name, kind=KIND_COMPANY, owner_user_id=principal.user_id
    )
    await provisioning.create_workspace(session, name=body.name, organization_id=org.id)
    note(target=org.name)
    return OrgRef(
        id=org.id, name=org.name, slug=org.slug, kind=org.kind, plan=org.plan, role="OWNER"
    )


@common_router.delete("/auth/organizations")
async def delete_organization(
    body: ConfirmIn,
    principal: Principal = Depends(require_role("OWNER")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Delete the caller's organization and everything in it — every workspace with its traces
    and blobs, the members, the pending invites, the org itself.

    Owner only, and only the org you're currently in (no id parameter, so it can't be aimed at
    someone else's). Confirm by sending the organization's exact name.

    Two refusals, both about not stranding people: a personal account is your own login and has
    no other org to fall back to, and an org you have no alternative to would leave you with
    nothing to sign in to. The members of a deleted org keep their accounts and their other orgs;
    a member for whom this was the only one (an account created by invite has no personal org)
    gets a personal org first, as leaving does (`remove_member`).
    """
    org = await _require_org(principal, session)
    if org.kind != KIND_COMPANY:
        raise HTTPException(400, "a personal account can't be deleted — it is your own login")
    if body.confirm != org.name:
        raise HTTPException(
            400, f"confirm must be exactly the organization name ('{org.name}')"
        )
    # Where the caller lands afterwards; also proves they aren't deleting their only way in.
    survivor = next(
        (
            p.id
            for (p, _role) in await queries.user_workspaces(session, principal.user_id or "")
            if p.organization_id != org.id
        ),
        None,
    )
    if survivor is None:
        raise HTTPException(
            409,
            "this is your only organization — deleting it would leave you with no workspace "
            "to sign in to",
        )

    # Before anything is deleted, so a delete that dies half-way strands nobody either. Local
    # accounts only: a Clerk user's memberships come from the identity provider, not from here.
    for member, _role in await queries.organization_members(session, org.id):
        if member.id == principal.user_id or member.source != "local":
            continue
        if not any(
            p.organization_id != org.id
            for (p, _r) in await queries.user_workspaces(session, member.id)
        ):
            await provisioning.create_personal_org(
                session,
                user_id=member.id,
                name=(member.display_name or (member.email or "").split("@")[0]),
            )
    await session.commit()

    org_id, org_name = org.id, org.name

    def work() -> dict:
        with SyncSessionLocal() as s:
            ids = repositories.organization_projects(s, org_id)
            return {pid: repositories.project_get(s, pid).name for pid in ids}

    project_ids = await run_in_threadpool(work)
    deleted: dict[str, int] = {"workspaces": len(project_ids)}
    for pid, project_name in project_ids.items():
        # ClickHouse and S3 first — a database cascade would leave both behind forever.
        await deletes.delete_project_events(pid)
        # One entry each: if a later step fails the organization survives, minus these.
        await record_now("delete_workspace", target=project_name, project_id=pid)

        def drop(pid: str = pid) -> None:
            with SyncSessionLocal() as s:
                repositories.project_delete(s, pid, usage_heir_id=None)

        await run_in_threadpool(drop)
        # Blobs + masked rows in the background: inline, one big workspace's bucket purge
        # outlived the request and was killed half-way. The nightly orphan sweep backstops it.
        await run_in_threadpool(purge_service.schedule_purge, pid, None)

    def finish() -> dict:
        with SyncSessionLocal() as s:
            return repositories.organization_delete(s, org_id)

    deleted.update(await run_in_threadpool(finish))
    note(target=org_name, workspaces=len(project_ids))
    log.info(
        "organization_deleted", organization_id=org_id, name=org_name, by=principal.user_id
    )
    return {"deleted": deleted, "switch_to": survivor}


@common_router.get("/auth/members", response_model=list[MemberSummary])
async def list_members(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> list[MemberSummary]:
    """Who is in the caller's organization. Any member may see their teammates."""
    org = await _require_org(principal, session)
    return [
        MemberSummary(
            user_id=u.id, email=u.email, display_name=u.display_name or "", role=role
        )
        for (u, role) in await queries.organization_members(session, org.id)
    ]


# ── local mode ────────────────────────────────────────────────────────────────

@local_router.post("/auth/register", response_model=SessionOut, dependencies=[Depends(limit("register", 5))])
async def register(
    body: RegisterIn, session: AsyncSession = Depends(get_session)
) -> SessionOut:
    """Create an account. On hosted cloud (`ALLOW_PUBLIC_SIGNUP`) anyone may register and gets
    their own personal organization; self-hosted, the first registrant claims the deployment as a
    company org and everyone else arrives by invite."""
    email = body.email.lower().strip()
    first_user = not await provisioning.any_local_user(session)
    if not first_user and not settings.allow_public_signup:
        raise HTTPException(409, "registration is invite-only; ask an owner for an invite")
    if not first_user and await queries.local_user_by_email(session, email):
        raise HTTPException(409, "an account with that email already exists")
    make = provisioning.bootstrap_owner if first_user else provisioning.signup_personal
    project, user = await make(
        session,
        email=email,
        password_hash=passwords.hash_password(body.password),
        display_name=body.display_name,
        workspace_name=body.workspace_name,
    )
    await record_sign_in(session, user.id, user.email, "sign_up")
    return SessionOut(
        token=tokens.issue_session(user.id, token_version=user.token_version),
        user_id=user.id,
        project_id=project.id,
    )


@local_router.post("/auth/change-password")
async def change_password(
    body: ChangePasswordIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Change the signed-in local user's password (verifies the current one first)."""
    if not principal.user_id:
        raise HTTPException(400, "not signed in")
    user = await queries.get_user(session, principal.user_id)
    if not user or not user.password_hash:
        raise HTTPException(404, "no local password for this account")
    if not passwords.verify_password(body.current_password, user.password_hash):
        raise HTTPException(401, "current password is incorrect")
    user.password_hash = passwords.hash_password(body.new_password)
    # Changing a password signs out every OTHER device — the standard meaning of the action, and
    # the only lever a user has if they think someone is in their account. The fresh token below
    # keeps THIS device signed in; without it the caller would log themselves out.
    user.token_version = (user.token_version or 0) + 1
    await session.commit()
    await record_sign_in(session, user.id, user.email, "change_password")
    return {"ok": True, "token": tokens.issue_session(user.id, token_version=user.token_version)}


@local_router.post("/auth/forgot-password", dependencies=[Depends(limit("forgot", 5))])
async def forgot_password(
    body: ForgotPasswordIn,
    background: BackgroundTasks,
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker),
) -> dict:
    """Request a reset link. **Always** reports the same thing, whether or not the email has an
    account — an unauthenticated caller does not get to enumerate users. The raw token is only
    ever delivered by email; it is never in this response.

    The same thing in the same time, too: the lookup, the grant and the mail all run after the
    response. Done inline, a known address waited for the insert and the mail call while an
    unknown one returned at once — an account-existence oracle by stopwatch.

    With Resend unconfigured (the self-host default) nothing is sent. Recover such an account with
    `python -m tracely.auth.reset_link <email>` on the server, which prints the link directly.
    """
    background.add_task(_send_reset, sessions, body.email)
    return {"ok": True, "message": "If that email has an account, a reset link is on its way."}


async def _send_reset(sessions: async_sessionmaker[AsyncSession], email: str) -> None:
    try:
        async with sessions() as session:
            grant = await password_reset.create_reset(session, email)
        if grant and mailer.email_enabled():
            raw, user = grant
            await mailer.send_password_reset_email(to=user.email, raw_token=raw)
    except Exception:
        # After the response: nobody is left to tell but the log.
        log.exception("password_reset_send_failed")


@local_router.post("/auth/reset-password", response_model=SessionOut, dependencies=[Depends(limit("reset", 10))])
async def reset_password(
    body: ResetPasswordIn, session: AsyncSession = Depends(get_session)
) -> SessionOut:
    """Consume a reset token and set the new password. Unknown, expired and already-used tokens
    all return the same 400 — telling them apart only helps someone guessing."""
    user = await password_reset.consume_reset(session, body.token, body.new_password)
    if user is None:
        raise HTTPException(400, "this reset link is invalid or has expired")
    await record_sign_in(session, user.id, user.email, "reset_password")
    principal = await select_membership(user.id, None, session, kind="local")
    return SessionOut(
        token=tokens.issue_session(user.id, token_version=user.token_version),
        user_id=user.id,
        project_id=principal.project_id,
    )


@local_router.post("/auth/login", response_model=SessionOut, dependencies=[Depends(limit("login", 20))])
async def login(
    body: LoginIn, session: AsyncSession = Depends(get_session)
) -> SessionOut | JSONResponse:
    user = await queries.local_user_by_email(session, body.email.lower().strip())
    ok = passwords.verify_password(body.password, user.password_hash if user else None)
    if not ok or not user or not user.is_active:
        # After the response: done inline, a known address would answer measurably later than an
        # unknown one. An unknown address belongs to no organization, so there is no log for it.
        task = (
            BackgroundTask(record_sign_in, session, user.id, user.email, "sign_in_failed")
            if user
            else None
        )
        return JSONResponse({"detail": "invalid email or password"}, 401, background=task)
    principal = await select_membership(user.id, None, session, kind="local")
    await record_sign_in(session, user.id, user.email, "sign_in")
    return SessionOut(
        token=tokens.issue_session(user.id, token_version=user.token_version),
        user_id=user.id,
        project_id=principal.project_id,
    )


@local_router.post("/auth/invitations", response_model=InviteOut)
async def create_invitation(
    body: InviteIn,
    principal: Principal = Depends(require_role("OWNER", "ADMIN")),
    session: AsyncSession = Depends(get_session),
) -> InviteOut:
    """Invite someone into the caller's ORGANIZATION — they get access to all of its workspaces.
    409 when the org has no seat left, or when it's a personal account (which can never be
    joined)."""
    role = body.role.upper()
    if role not in ("ADMIN", "MEMBER"):
        raise HTTPException(400, "role must be ADMIN or MEMBER")
    org = await _require_org(principal, session)
    await provisioning.assert_can_add_seat(session, org)
    raw, token_hash = invitations.new_invite_token()
    inv = await provisioning.create_invitation(
        session,
        organization_id=org.id,
        email=body.email,
        role=role,
        invited_by=principal.user_id,
        token_hash=token_hash,
    )
    note(target=inv.email, role=inv.role)
    # Best-effort: email the invite link when Resend is configured. The raw token is always returned
    # so the UI can still surface the link manually (and as a fallback if delivery fails).
    emailed = False
    if mailer.email_enabled():
        inviter = None
        if principal.user_id:
            u = await queries.get_user(session, principal.user_id)
            inviter = (u.display_name or u.email) if u else None
        emailed = await mailer.send_invite_email(
            to=inv.email,
            raw_token=raw,
            project_name=org.name,
            inviter=inviter,
        )
    return InviteOut(
        id=inv.id,
        email=inv.email,
        role=inv.role,
        token=raw,
        expires_at=inv.expires_at.isoformat(),
        emailed=emailed,
    )


@local_router.get("/auth/invitations", response_model=list[InviteSummary])
async def list_invitations(
    principal: Principal = Depends(require_role("OWNER", "ADMIN")),
    session: AsyncSession = Depends(get_session),
) -> list[InviteSummary]:
    org = await _require_org(principal, session)
    rows = await queries.invitations_for_org(session, org.id)
    return [
        InviteSummary(
            id=i.id,
            email=i.email,
            role=i.role,
            status=i.status,
            created_at=i.created_at.isoformat() if i.created_at else None,
        )
        for i in rows
    ]


@local_router.delete("/auth/invitations/{invite_id}")
async def revoke_invitation(
    invite_id: str,
    principal: Principal = Depends(require_role("OWNER", "ADMIN")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    org = await _require_org(principal, session)
    inv = await queries.invitation_get(session, org.id, invite_id)
    if not inv:
        raise HTTPException(404, "invitation not found")
    if inv.status == "PENDING":
        inv.status = "REVOKED"
        await session.commit()
    note(target=inv.email, role=inv.role)
    return {"ok": True}


@local_router.delete("/auth/members/{user_id}")
async def remove_member(
    user_id: str,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Give up a seat, or take one away.

    One endpoint for both, because they are the same row: removing yourself is leaving, removing
    someone else needs OWNER/ADMIN. Access is derived from the membership, so dropping it revokes
    every workspace in the org at once — and only ever inside the caller's own org, since that is
    the only one this can be aimed at. The person keeps their account, their other orgs and their
    own data.

    Local mode only: under Clerk the identity provider owns membership and `get_principal`
    re-upserts the row from the verified JWT on the very next request, so a delete here would
    silently undo itself.

    Two refusals, both about not stranding someone: an org must keep an OWNER (a sole owner who
    wants out deletes the org instead), and a personal account is your own login. Leaving your
    only org is NOT a refusal — an account created by invite has no personal org, so refusing
    there meant an invited teammate could never leave. They get one on the way out instead.
    """
    org = await _require_org(principal, session)
    members = await queries.organization_members(session, org.id)
    target = next(((u, role) for (u, role) in members if u.id == user_id), None)
    if target is None:
        raise HTTPException(404, "not a member of this organization")
    target_role = target[1]
    is_self = user_id == principal.user_id

    if not is_self and principal.role not in ("OWNER", "ADMIN"):
        raise HTTPException(403, "only owners and admins can remove a member")
    if target_role == "OWNER" and not is_self and principal.role != "OWNER":
        raise HTTPException(403, "only an owner can remove another owner")
    # Before the owner checks: the sole owner of a personal account is in that seat by
    # construction, and "delete the organization instead" is not advice you can act on there.
    if is_self and org.kind != KIND_COMPANY:
        raise HTTPException(400, "a personal account can't be left — it is your own login")
    if target_role == "OWNER" and sum(1 for (_u, r) in members if r == "OWNER") == 1:
        raise HTTPException(
            409, "an organization must keep an owner — delete the organization instead"
        )

    switch_to: str | None = None
    if is_self:
        # Where the caller lands afterwards. Read before the delete, while the membership still
        # resolves the workspaces.
        switch_to = next(
            (
                p.id
                for (p, _role) in await queries.user_workspaces(session, user_id)
                if p.organization_id != org.id
            ),
            None,
        )
        if switch_to is None:
            # Nowhere to land: an invited teammate never got a personal org, so this company is
            # their whole account. Give them one rather than trapping them in it.
            me = await queries.get_user(session, user_id)
            landing = await provisioning.create_personal_org(
                session,
                user_id=user_id,
                name=((me.display_name if me else "") or (me.email if me else "").split("@")[0]),
            )
            switch_to = landing.id

    target_email = target[0].email
    await queries.remove_organization_member(session, org.id, user_id)
    note(target=target_email, role=target_role, left=is_self)
    log.info(
        "organization_member_removed",
        organization_id=org.id,
        user_id=user_id,
        by=principal.user_id,
        left=is_self,
    )
    return {"ok": True, "switch_to": switch_to}


@local_router.post("/auth/invitations/accept", response_model=SessionOut, dependencies=[Depends(limit("accept", 10))])
async def accept_invitation(
    body: AcceptInviteIn, session: AsyncSession = Depends(get_session)
) -> SessionOut:
    user, project = await provisioning.accept_invitation(
        session,
        raw_token=body.token,
        password=body.password,
        display_name=body.display_name,
    )
    await record_sign_in(session, user.id, user.email, "accept_invitation", project.organization_id)
    return SessionOut(
        token=tokens.issue_session(user.id, token_version=user.token_version),
        user_id=user.id,
        project_id=project.id,
    )


# ── clerk mode ────────────────────────────────────────────────────────────────

@clerk_router.post("/auth/sync", response_model=MeOut)
async def sync(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> MeOut:
    # get_principal already upserted the user/project/membership from the verified Clerk JWT
    return await _build_me(principal, session)
