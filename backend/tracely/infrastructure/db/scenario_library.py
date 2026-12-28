"""Immutable builder snapshots. A series has one writer per revision."""

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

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
