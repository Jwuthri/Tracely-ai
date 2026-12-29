"""Immutable builder snapshots. A series has one writer per revision."""

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, UniqueConstraint, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from tracely.infrastructure.db.base import Base


class LibraryVersion(Base):
    __tablename__ = "scenario_library_versions"
    __table_args__ = (
        UniqueConstraint("project_id", "series", "revision", name="uq_library_revision"),
        Index("ix_library_recent", "project_id", "created_at"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    series: Mapped[str] = mapped_column(String(36))
    revision: Mapped[int] = mapped_column()
    title: Mapped[str] = mapped_column(String(100))
    flow: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def version_get(s: Session, project_id: str, version_id: str) -> LibraryVersion | None:
    return s.scalar(
        select(LibraryVersion).where(
            LibraryVersion.project_id == project_id, LibraryVersion.id == version_id
        )
    )


def versions_page(s: Session, project_id: str, page: int, size: int):
    """One page, newest first, plus one row so the caller knows whether there are more."""
    return s.scalars(
        select(LibraryVersion)
        .where(LibraryVersion.project_id == project_id)
        .order_by(LibraryVersion.created_at.desc(), LibraryVersion.id.desc())
        .offset(page * size)
        .limit(size + 1)
    )
