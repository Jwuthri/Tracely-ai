"""Triage metadata only. Source evidence stays authoritative."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from tracely.infrastructure.db.base import Base


class InboxState(Base):
    __tablename__ = "inbox_state"

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    item: Mapped[str] = mapped_column(String(64), primary_key=True)
    revision: Mapped[str] = mapped_column(String(36))
    owner: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    snoozed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved: Mapped[bool]
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
