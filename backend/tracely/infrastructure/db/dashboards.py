"""Saved dashboards, and the names behind the ids their charts group by."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tracely.infrastructure.db.base import Base
from tracely.infrastructure.db.models import Agent, AgentVersion


def _now() -> datetime:
    return datetime.now(UTC)


class Dashboard(Base):
    __tablename__ = "dashboards"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    config: Mapped[dict] = mapped_column(JSON)
    # Two people can have one dashboard open. A save names the revision it started from.
    revision: Mapped[int] = mapped_column(Integer, default=1)
    author: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


async def for_project(s: AsyncSession, project_id: str) -> list[Dashboard]:
    return list(await s.scalars(
        select(Dashboard).where(Dashboard.project_id == project_id)
        .order_by(Dashboard.created_at, Dashboard.id)
    ))


async def count(s: AsyncSession, project_id: str) -> int:
    return await s.scalar(
        select(func.count()).select_from(Dashboard).where(Dashboard.project_id == project_id)
    ) or 0


async def locked(s: AsyncSession, project_id: str, dashboard_id: str) -> Dashboard | None:
    return await s.scalar(
        select(Dashboard).where(Dashboard.project_id == project_id, Dashboard.id == dashboard_id)
        .with_for_update()
    )


async def agent_names(s: AsyncSession, project_id: str) -> dict[str, str]:
    rows = await s.execute(select(Agent.id, Agent.slug).where(Agent.project_id == project_id))
    return {id: slug for id, slug in rows}


async def version_names(s: AsyncSession, project_id: str) -> dict[str, tuple[str, str]]:
    """`{version id: (agent slug, version label)}`: two agents can both have a `v3`."""
    rows = await s.execute(
        select(AgentVersion.id, Agent.slug, AgentVersion.label, AgentVersion.config_hash)
        .join(Agent, Agent.id == AgentVersion.agent_id).where(Agent.project_id == project_id)
    )
    return {id: (slug, label or config_hash) for id, slug, label, config_hash in rows}
