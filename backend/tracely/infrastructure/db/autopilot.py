"""One bounded scan history and hourly schedule per project."""

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from tracely.infrastructure.db.base import Base


class Autopilot(Base):
    __tablename__ = "petri_autopilot"

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    revision: Mapped[str] = mapped_column(String(36))
    enabled: Mapped[bool] = mapped_column(Boolean)
    due: Mapped[int] = mapped_column(Integer)
    budget: Mapped[int] = mapped_column(Integer)
    history: Mapped[list] = mapped_column(JSON)
