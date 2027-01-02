"""Postgres access for the log of user actions. Insert, read and expire: there is deliberately no
function that updates an entry or deletes a chosen one."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from tracely.infrastructure.db.models import OrgMembership, Project, User, UserAction

# Stated in docs/pages/product/settings.mdx and returned by the API. Change them together.
RETENTION_DAYS = 365


async def append(session: AsyncSession, **entry) -> None:
    """One entry. Fills in the organization and the actor's email when the caller has only ids. A
    workspace with no organization has nobody who could read a log, so nothing is written."""
    if not entry.get("organization_id"):
        entry["organization_id"] = await session.scalar(
            select(Project.organization_id).where(Project.id == entry["project_id"])
        )
    if not entry["organization_id"]:
        return
    if not entry.get("actor"):
        email = await session.scalar(select(User.email).where(User.id == entry.get("actor_id")))
        entry["actor"] = email or entry.get("actor_id") or "unknown"
    session.add(UserAction(**entry))
    await session.commit()


async def append_for_user(
    session: AsyncSession, user_id: str, *, organization_id: str | None = None, **entry
) -> None:
    """The same entry in every organization the person belongs to (a sign-in reaches all of them),
    or in just one: joining an organization is no business of the person's others."""
    orgs = await session.scalars(
        select(OrgMembership.organization_id).where(OrgMembership.user_id == user_id)
    )
    session.add_all(
        UserAction(organization_id=org, actor_id=user_id, **entry)
        for org in orgs.all()
        if organization_id in (None, org)
    )
    await session.commit()


async def page(
    session: AsyncSession,
    organization_id: str,
    *,
    area: str | None = None,
    search: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    before: int | None = None,
    limit: int = 50,
) -> list[tuple[UserAction, str | None]]:
    """Newest first, each with its workspace's current name (None once that is deleted)."""
    q = (
        select(UserAction, Project.name)
        .outerjoin(Project, Project.id == UserAction.project_id)
        .where(UserAction.organization_id == organization_id)
        .order_by(UserAction.id.desc())
        .limit(limit)
    )
    if area:
        q = q.where(UserAction.area == area)
    if search:
        q = q.where(
            or_(
                UserAction.actor.icontains(search, autoescape=True),
                UserAction.target.icontains(search, autoescape=True),
            )
        )
    if since:
        q = q.where(UserAction.at >= since)
    if until:
        q = q.where(UserAction.at < until)
    if before:
        q = q.where(UserAction.id < before)
    return [(row, name) for row, name in (await session.execute(q)).all()]


async def areas(session: AsyncSession, organization_id: str) -> list[str]:
    return sorted(
        await session.scalars(
            select(UserAction.area).where(UserAction.organization_id == organization_id).distinct()
        )
    )


def expire(s: Session) -> int:
    n = s.execute(
        delete(UserAction).where(UserAction.at < datetime.now(UTC) - timedelta(days=RETENTION_DAYS))
    ).rowcount
    s.commit()
    return int(n or 0)
